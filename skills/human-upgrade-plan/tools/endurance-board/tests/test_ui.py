"""Real-browser acceptance tests against the loopback server.

Playwright is a development/test dependency only; the application runtime uses
the Python standard library and a local browser.
"""

import os
import re
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from endurance.service import EnduranceService
from server import create_server

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - optional developer test dependency
    sync_playwright = None
    expect = None

ROOT = Path(__file__).resolve().parents[1]


def chrome_executable():
    override = os.environ.get("ENDURANCE_TEST_BROWSER")
    candidates = [
        override,
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def compact(text):
    return re.sub(r"\s+", " ", text or "").strip()


@unittest.skipIf(sync_playwright is None, "Playwright is not installed; UI acceptance test skipped")
class EnduranceBrowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="endurance-ui-"))
        self.service = EnduranceService(self.tmp)
        self.httpd = create_server(self.service, port=0, verbose=False)
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.pw = sync_playwright().start()
        launch_options = {"headless": True}
        executable = chrome_executable()
        if executable:
            launch_options["executable_path"] = executable
        self.browser = self.pw.chromium.launch(**launch_options)
        self.screenshots = self.tmp / "screenshots"
        self.screenshots.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.browser.close()
        self.pw.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --------------------------------------------------------------- utilities
    def wait_modal_closed(self, page, timeout=7000):
        expect(page.locator("#modal")).to_be_hidden(timeout=timeout)

    def new_page(self, width=1440, height=1000):
        context = self.browser.new_context(
            viewport={"width": width, "height": height}, accept_downloads=True,
            locale="zh-CN",
        )
        page = context.new_page()
        errors = []
        external = []
        page.on("pageerror", lambda error: errors.append("pageerror: " + str(error)))
        page.on("console", lambda message: errors.append("console: " + message.text)
                if message.type == "error" else None)
        page.on("request", lambda request: external.append(request.url)
                if not (request.url.startswith(self.base) or request.url.startswith("data:")
                        or request.url.startswith("blob:")) else None)
        page.goto(self.base + "/", wait_until="networkidle")
        return context, page, errors, external

    def wait_text(self, page, selector, text, timeout=6000):
        # Text is often split across sibling elements (strong/span) and the DOM
        # textContent has no visual spacing between those nodes.  Match all
        # non-whitespace characters in order with optional whitespace between.
        compacted = re.sub(r"\s+", "", text)
        pattern = re.compile(r"\s*".join(re.escape(char) for char in compacted))
        expect(page.locator(selector).first).to_contain_text(pattern, timeout=timeout)

    def wait_count(self, page, selector, count, timeout=6000):
        expect(page.locator(selector)).to_have_count(count, timeout=timeout)

    def assert_no_overflow(self, page, label):
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        self.assertLessEqual(overflow, 0, f"横向溢出 {overflow}px at {label}")

    def switch_to_demo(self, page):
        page.locator(".header-actions [data-action='open-data']").click()
        page.locator("#modal [data-action='switch-mode']").click()
        self.wait_modal_closed(page)
        expect(page.locator("#mode-pill")).to_contain_text("演示数据")
        self.wait_text(page, "h1", "10月16日")

    def hide_toast(self, page):
        page.evaluate(
            "document.activeElement?.blur?.();"
            "document.getElementById('toast').classList.remove('is-visible');"
            "document.querySelector('.skip-link')?.style.setProperty('display','none')"
        )
        page.wait_for_timeout(260)

    def click_nav(self, page, tab):
        page.locator(f".main-nav [data-action='set-tab'][data-tab='{tab}']").click()
        page.wait_for_timeout(120)

    def post_from_page(self, page, path, payload):
        return page.evaluate(
            """async ([path, payload]) => {
                const s = await (await fetch('/api/session', {credentials:'same-origin'})).json();
                const r = await fetch(path, {method:'POST', credentials:'same-origin',
                    headers:{'Content-Type':'application/json','X-CSRF-Token':s.csrf_token},
                    body:JSON.stringify(payload)});
                return {status:r.status, body:await r.json()};
            }""",
            [path, payload],
        )

    # ----------------------------------------------------------- desktop flow
    def test_desktop_responsive_core_flow_and_backup_restore(self):
        context, page, errors, external = self.new_page(1440, 1000)
        try:
            # Personal space starts genuinely empty: no demo values on personal pages.
            self.wait_text(page, ".big-progress", "暂无")
            self.assertIn("个人记录", page.locator("#mode-pill").inner_text())
            self.assertIn("设置你的训练目标", page.locator(".page-heading").inner_text())
            self.wait_text(page, ".hero-card", "留一点空白")
            self.switch_to_demo(page)

            # The fixed demo opens at Friday 2026-10-16 with the expected baseline.
            self.wait_text(page, ".big-progress", "2 / 5 堂完成")
            self.wait_text(page, ".progress-due", "已到期 2 / 3")
            self.wait_text(page, ".progress-caption", "115 / 220 分钟")
            self.wait_text(page, ".hero-card", "上肢推拉")
            self.wait_text(page, ".advice-note", "先看热身反馈")
            self.assertIn("未连接手表", page.locator("#source-status").inner_text())

            # Responsive matrix: five widths × three pages; navigation and content stay readable.
            for width in (1440, 1024, 768, 390, 360):
                page.set_viewport_size({"width": width, "height": 960})
                for tab in (0, 1, 2):
                    self.click_nav(page, tab)
                    self.assert_no_overflow(page, f"{width}px tab {tab}")
                    self.assertTrue(page.locator("h1").is_visible())
                    self.assertTrue(page.locator("h1").inner_text().strip())
                    nav_boxes = page.locator(".main-nav .nav-btn").evaluate_all(
                        "els => els.map(e => { const r=e.getBoundingClientRect(); return [r.left,r.right]; })")
                    self.assertTrue(all(left >= 0 and right <= width for left, right in nav_boxes),
                                    f"导航在 {width}px 超出视口")
            page.set_viewport_size({"width": 1440, "height": 1000})
            self.click_nav(page, 0)
            self.wait_text(page, "h1", "10月16日")
            self.wait_text(page, ".big-progress", "2 / 5 堂完成")
            self.hide_toast(page)
            page.screenshot(path=str(self.screenshots / "desktop-overview.png"), full_page=True)

            # Body self-report → explainable low-energy/time-shortage advice.
            page.locator(".well-card [data-action='open-checkin']").first.click()
            checkin = page.locator("form[data-form='checkin']")
            checkin.locator("[name='energy']").select_option("low")
            checkin.locator("[name='available_minutes']").fill("40")
            checkin.locator("[name='fatigue_note']").fill("昨晚睡得少，今天只有 40 分钟。")
            checkin.locator("button[type='submit']").click()
            self.wait_text(page, ".advice-note", "考虑缩短训练")
            advice = compact(page.locator(".advice-note").inner_text())
            self.assertIn("原计划：上肢推拉 · 45 分钟", advice)
            self.assertIn("今日可用：40 分钟", advice)
            self.assertNotIn("恢复评分：", advice)
            self.assertIn("查看可调整选项", advice)
            page.locator(".advice-options [data-action='open-adapt']").click()
            self.wait_count(page, ".option-card", 3)
            options_text = compact(page.locator(".modal-body").inner_text())
            self.assertIn("保留原计划", options_text)
            self.assertIn("暂无明确来源", options_text)
            self.assertIn("调整日期或时间", options_text)
            self.assertTrue(page.locator(".option-card").nth(1).is_disabled())
            page.locator("#modal [data-action='close-modal']").first.click()
            self.wait_modal_closed(page)

            # Restore the demo self-report, then use the 20-second feedback path.
            page.locator(".well-card [data-action='open-checkin']").first.click()
            checkin = page.locator("form[data-form='checkin']")
            checkin.locator("[name='energy']").select_option("ok")
            checkin.locator("[name='available_minutes']").fill("45")
            checkin.locator("[name='fatigue_note']").fill("腿部略酸，今天只有 45 分钟。")
            checkin.locator("button[type='submit']").click()
            self.wait_text(page, ".advice-note", "先看热身反馈")

            page.locator(".hero-card [data-action='open-feedback']").click()
            feedback = page.locator("form[data-form='activity']")
            self.assertEqual(feedback.locator("[name='date']").input_value(), "2026-10-16")
            self.assertIsNotNone(feedback.locator("[name='date']").get_attribute("readonly"))
            self.assertEqual(feedback.locator("[name='minutes']").input_value(), "45")
            self.assertEqual(feedback.locator("[data-actual-row]").count(), 3)
            feedback.locator("[name='minutes']").fill("42")
            feedback.locator("[name='rpe']").fill("6")
            feedback.locator("[name='warm_feedback']").select_option("just_right")
            feedback.locator("[name='notes']").fill("状态不错，最后一组还有余力。")
            feedback.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.wait_text(page, ".big-progress", "3 / 5 堂完成")
            self.wait_text(page, ".progress-due", "已到期 3 / 4")
            self.wait_text(page, ".progress-caption", "157 / 220 分钟")

            # Editing the same feedback updates the primary activity and never adds a duplicate.
            page.locator(".hero-card [data-action='open-feedback']").click()
            feedback = page.locator("form[data-form='activity']")
            self.assertEqual(feedback.locator("[name='minutes']").input_value(), "42")
            feedback.locator("[name='minutes']").fill("44")
            feedback.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.wait_text(page, ".progress-caption", "159 / 220 分钟")
            state = page.evaluate(
                "fetch('/api/state?mode=demo&date=2026-10-16').then(r => r.json())")
            friday_plan = next(p for p in state["plans"]
                               if p["date"] == "2026-10-16" and p["type"] == "strength")
            linked = [a for a in state["activities"] if a["plan_id"] == friday_plan["id"]]
            self.assertEqual(len(linked), 1)
            self.assertEqual(linked[0]["minutes"], 44)
            self.assertEqual(len(linked[0]["exercises"]), 3)

            # Detail → blocks, structured exercises, real exercise details, feedback, history.
            page.locator(".hero-card [data-action='open-detail']").click()
            detail = compact(page.locator("#modal").inner_text())
            self.wait_text(page, "#modal", "已记录反馈")
            for text in ("01", "热身", "02", "主课", "03", "放松", "上斜哑铃推举",
                         "实际 3 组 × 8 次", "重量待定", "实际 44 分钟"):
                self.assertIn(text, detail)
            page.locator("#modal [data-action='close-modal']").first.click()
            self.wait_modal_closed(page)

            # Weekly review links back to details and recalculates from the same records.
            self.click_nav(page, 2)
            self.wait_text(page, "h1", "一周复盘")
            metrics = compact(page.locator(".review-metrics").inner_text())
            self.assertIn("3 / 5 堂", metrics)
            self.assertIn("159 分钟", metrics)
            self.assertIn("5 km", metrics)
            self.assertIn("3 堂", metrics)
            review_text = compact(page.locator(".review-card").inner_text())
            self.assertIn("只根据记录", review_text)
            self.assertIn("确认前不会自动改课", review_text)
            self.assertIn("上肢推拉", page.locator(".review-days").inner_text())
            self.assert_no_overflow(page, "review desktop")
            self.hide_toast(page)
            page.screenshot(path=str(self.screenshots / "desktop-review.png"), full_page=True)
            # Clicking a review row returns to its original detail.
            page.locator(".review-days [data-action='open-detail']").filter(
                has_text="下肢力量").first.click()
            self.wait_text(page, "#modal", "部分完成")
            self.wait_text(page, "#modal", "臀桥只做了 1 组")
            page.locator("#modal [data-action='close-modal']").first.click()
            self.wait_modal_closed(page)

            # Calendar: add two sessions on the same future date, including structured strength.
            self.click_nav(page, 1)
            self.wait_text(page, "h1", "训练日历")
            page.locator(".cal-cell[data-date='2026-10-19']").click()
            self.wait_text(page, "#agenda-title", "10月19日")
            page.locator(".agenda-actions [data-action='open-plan-form']").click()
            plan_form = page.locator("#plan-form")
            plan_form.locator("[name='title']").fill("恢复慢跑")
            plan_form.locator("[name='type']").select_option("run")
            plan_form.locator("[name='time']").fill("07:30")
            plan_form.locator("[name='minutes']").fill("30")
            plan_form.locator("[name='purpose']").fill("周末轻松恢复。")
            plan_form.locator("[name='block_warmup_minutes']").fill("5")
            plan_form.locator("[name='block_warmup_notes']").fill("快走 5 分钟。")
            plan_form.locator("[name='block_main_minutes']").fill("20")
            plan_form.locator("[name='block_main_notes']").fill("轻松跑 20 分钟。")
            plan_form.locator("[name='block_cooldown_minutes']").fill("5")
            plan_form.locator("[name='block_cooldown_notes']").fill("步行 5 分钟。")
            plan_form.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.wait_count(page, ".agenda-row", 1)
            self.wait_text(page, ".agenda-card", "恢复慢跑")
            self.wait_text(page, "h1", "训练日历")

            page.locator(".agenda-actions [data-action='open-plan-form']").click()
            plan_form = page.locator("#plan-form")
            plan_form.locator("[name='title']").fill("晚间核心")
            plan_form.locator("[name='time']").fill("18:30")
            plan_form.locator("[name='minutes']").fill("25")
            plan_form.locator("[name='block_warmup_minutes']").fill("5")
            plan_form.locator("[name='block_main_minutes']").fill("15")
            plan_form.locator("[name='block_cooldown_minutes']").fill("5")
            plan_form.locator("[data-action='add-plan-exercise']").click()
            row = plan_form.locator("[data-plan-ex-row]").last
            row.locator("[name='ex_name']").fill("平板支撑")
            row.locator("[name='ex_sets']").fill("3")
            row.locator("[name='ex_reps']").fill("1")
            row.locator("[name='ex_kg']").fill("0")
            row.locator("[name='ex_rir']").fill("2")
            row.locator("[name='ex_rest']").fill("60")
            plan_form.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.wait_count(page, ".agenda-row", 2)
            rows_text = compact(page.locator(".agenda-card").inner_text())
            self.assertIn("恢复慢跑", rows_text)
            self.assertIn("晚间核心", rows_text)
            self.assert_no_overflow(page, "calendar desktop")
            self.hide_toast(page)
            page.screenshot(path=str(self.screenshots / "desktop-calendar.png"), full_page=True)

            # Navigate Home to that non-today date through the week strip; two session tabs appear.
            self.click_nav(page, 0)
            self.wait_text(page, "h1", "10月16日")
            page.locator(".week-card [data-action='next-week']").click()
            self.wait_text(page, "h1", "10月23日")
            page.locator(".week-card .day-head[data-date='2026-10-19']").click()
            self.wait_text(page, "h1", "10月19日")
            self.wait_count(page, ".session-tabs .session-tab", 2)
            self.wait_text(page, ".hero-card h2", "恢复慢跑")
            page.locator(".session-tabs [data-action='focus-plan']").filter(
                has_text="晚间核心").click()
            self.wait_text(page, ".hero-card h2", "晚间核心")

            # Move the second session to Oct 20 → old date no longer shows it; new version has history.
            self.click_nav(page, 1)
            self.wait_text(page, "h1", "训练日历")
            self.wait_count(page, ".agenda-row", 2)
            page.locator(".agenda-row").nth(1).locator("[data-action='move-plan']").click()
            move_form = page.locator("form[data-form='move']")
            move_form.locator("[name='new_date']").fill("2026-10-20")
            move_form.locator("[name='reason']").fill("临时加班，移到周二同一时段。")
            move_form.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.wait_text(page, "h1", "10月20日")
            self.wait_text(page, ".hero-card h2", "晚间核心")
            self.wait_text(page, "#toast", "已调课至 10月20日")
            self.click_nav(page, 1)
            page.locator(".cal-cell[data-date='2026-10-19']").click()
            self.wait_text(page, "#agenda-title", "10月19日")
            self.wait_count(page, ".agenda-row", 1)
            self.assertIn("恢复慢跑", compact(page.locator(".agenda-card").inner_text()))
            self.assertNotIn("晚间核心", compact(page.locator(".agenda-card").inner_text()))
            page.locator(".cal-cell[data-date='2026-10-20']").click()
            self.wait_text(page, "#agenda-title", "10月20日")
            self.wait_count(page, ".agenda-row", 1)
            self.assertIn("晚间核心", compact(page.locator(".agenda-card").inner_text()))
            page.locator(".agenda-row [data-action='open-detail']").first.click()
            self.wait_text(page, "#modal", "版本与调课记录")
            self.wait_text(page, "#modal", "临时加班，移到周二同一时段。")
            page.locator("#modal [data-action='close-modal']").first.click()
            self.wait_modal_closed(page)
            # Export complete backup via the UI download path.
            page.locator(".header-actions [data-action='open-data']").click()
            page.locator("#modal [data-action='export-backup']").click()
            self.wait_text(page, "#modal", "文件包含个人信息")
            with page.expect_download(timeout=8000) as download_info:
                page.locator("#modal [data-action='confirm-export']").click()
            download = download_info.value
            self.assertEqual(download.suggested_filename, "endurance-demo-2026-10-16.json")
            backup_path = self.tmp / "exported-backup.json"
            download.save_as(str(backup_path))
            self.assertTrue(backup_path.exists() and backup_path.stat().st_size > 1000)
            self.wait_modal_closed(page)
            self.wait_text(page, "#toast", "备份已导出")

            # Reset demo via typed secondary confirmation; it returns to the five-session baseline.
            page.locator(".header-actions [data-action='open-data']").click()
            page.locator("#modal [data-action='open-reset']").click()
            reset_form = page.locator("form[data-form='reset']")
            reset_form.locator("[name='confirmation']").fill("重置演示")
            reset_form.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.wait_text(page, "h1", "10月16日")
            self.wait_text(page, ".big-progress", "2 / 5 堂完成")
            self.wait_text(page, ".progress-caption", "115 / 220 分钟")

            # Re-import the downloaded backup through preview → confirm.
            page.locator("#import-file").set_input_files(str(backup_path))
            self.wait_text(page, "#modal", "导入预览")
            self.wait_text(page, "#modal", "确认导入")
            self.assertIn("新增", compact(page.locator("#modal .summary-grid").inner_text()))
            page.locator("#modal [data-action='confirm-import']").click()
            self.wait_modal_closed(page)
            self.wait_text(page, ".big-progress", "3 / 5 堂完成")
            self.wait_text(page, ".progress-caption", "159 / 220 分钟")
            restored = page.evaluate(
                "fetch('/api/state?mode=demo&date=2026-10-20').then(r => r.json())")
            titles = {(p["title"], p["date"]) for p in restored["plans"]}
            self.assertIn(("晚间核心", "2026-10-20"), titles)
            self.assertIn(("恢复慢跑", "2026-10-19"), titles)
            self.assertEqual(len([p for p in restored["plans"] if p["title"] == "晚间核心"]), 1)
            # Duplicate import is previewed as all-duplicate and cannot be confirmed.
            page.locator("#import-file").set_input_files(str(backup_path))
            self.wait_text(page, "#modal", "导入预览")
            self.wait_text(page, "#modal", "重复导入不会增加")
            self.assertTrue(page.locator("#modal [data-action='confirm-import']").is_disabled())
            page.locator("#modal [data-action='close-modal']").first.click()
            self.wait_modal_closed(page)

            self.hide_toast(page)
            page.screenshot(path=str(self.screenshots / "desktop-overview-restored.png"), full_page=True)

            # Plan-less extra work: has its own feedback path and adds actual load but
            # never enters the planned-session denominator.
            self.click_nav(page, 1)
            page.locator(".agenda-actions [data-action='open-feedback'][data-date='2026-10-16']").click()
            extra_form = page.locator("form[data-form='activity']")
            self.assertEqual(extra_form.get_attribute("data-plan-id"), "")
            self.assertTrue(extra_form.locator("[name='training_type']").is_visible())
            extra_form.locator("[name='training_type']").select_option("run")
            extra_form.locator("[name='minutes']").fill("20")
            extra_form.locator("[name='distance_km']").fill("3.2")
            extra_form.locator("[name='notes']").fill("晚饭后轻松补跑。")
            extra_form.locator("button[type='submit']").click()
            self.wait_modal_closed(page)
            self.click_nav(page, 0)
            self.wait_text(page, ".big-progress", "3 / 5 堂完成")
            self.wait_text(page, ".progress-caption", "179 / 220 分钟")
            self.assertIn("加练 · 跑步", compact(page.locator(".day-card.is-selected").inner_text()))
            extra_state = page.evaluate(
                "fetch('/api/state?mode=demo&date=2026-10-16').then(r => r.json())")
            extra = next(a for a in extra_state["activities"] if a["plan_id"] is None)
            self.assertEqual((extra["training_type"], extra["minutes"], extra["distance_km"]),
                             ("run", 20, 3.2))
            self.assertEqual(extra_state["week"]["extra_count"], 1)
            self.assertEqual(extra_state["week"]["planned_count"], 5)
            self.assertEqual(extra_state["week"]["completed_count"], 3)
            self.assertEqual(extra_state["week"]["actual_minutes"], 179)
            self.assertEqual(extra_state["week"]["actual_km"], 8.2)

            self.assertEqual(errors, [])
            self.assertEqual(external, [])
        finally:
            context.close()

    # ----------------------------------------------------------- mobile flow
    def test_mobile_390_reads_schedule_saves_feedback_and_returns_today(self):
        context, page, errors, external = self.new_page(390, 844)
        try:
            self.assert_no_overflow(page, "390px personal initial")
            self.switch_to_demo(page)
            self.assert_no_overflow(page, "390px demo overview")
            self.wait_text(page, ".big-progress", "2 / 5 堂完成")
            self.assertIn("10月16日", page.locator("h1").inner_text())

            # Read the full course detail on mobile; the modal fits and can scroll to its end.
            page.locator(".hero-card [data-action='open-detail']").click()
            self.wait_text(page, "#modal", "上斜哑铃推举")
            box = page.locator("#modal").bounding_box()
            self.assertIsNotNone(box)
            self.assertLessEqual(box["width"], 390)
            self.assertLessEqual(box["height"], 844)
            modal_text = compact(page.locator("#modal").inner_text())
            for text in ("热身", "主课", "放松", "绳索下压", "重量待定", "尚未反馈"):
                self.assertIn(text, modal_text)
            close = page.locator("#modal [data-action='close-modal']").last
            close.scroll_into_view_if_needed()
            self.assertTrue(close.is_visible())
            close.click()
            self.wait_modal_closed(page)

            # Record feedback from the 390px hero without opening any desktop control.
            page.locator(".hero-card [data-action='open-feedback']").click()
            feedback = page.locator("form[data-form='activity']")
            self.assertEqual(feedback.locator("[data-actual-row]").count(), 3)
            feedback.locator("[name='minutes']").fill("42")
            feedback.locator("[name='rpe']").fill("6")
            submit = feedback.locator("button[type='submit']")
            submit.scroll_into_view_if_needed()
            self.assertTrue(submit.is_visible())
            submit.click()
            self.wait_modal_closed(page)
            self.wait_text(page, ".big-progress", "3 / 5 堂完成")
            self.wait_text(page, ".progress-due", "已到期 3 / 4")
            self.wait_text(page, ".progress-caption", "157 / 220 分钟")
            self.assert_no_overflow(page, "390px overview after save")

            # Leave the current week and use the visible “今天” control to return.
            page.locator(".week-card [data-action='next-week']").click()
            self.wait_text(page, "h1", "10月23日")
            self.wait_text(page, ".big-progress", "暂无")
            page.locator(".week-card [data-action='this-week']").click()
            self.wait_text(page, "h1", "10月16日")
            self.wait_text(page, ".big-progress", "3 / 5 堂完成")
            self.wait_text(page, ".hero-card", "上肢推拉")
            self.assert_no_overflow(page, "390px returned today")

            # Calendar and review are readable at 390px and still have no horizontal overflow.
            self.click_nav(page, 1)
            self.wait_text(page, "h1", "训练日历")
            self.assertGreaterEqual(page.locator(".cal-cell").count(), 35)
            self.assertEqual(page.locator(".cal-cell[aria-label*='上肢推拉']").count() >= 1, True)
            self.assert_no_overflow(page, "390px calendar")
            self.click_nav(page, 2)
            self.wait_text(page, "h1", "一周复盘")
            self.wait_text(page, ".review-metrics", "157 分钟")
            self.assert_no_overflow(page, "390px review")

            self.click_nav(page, 0)
            self.wait_text(page, "h1", "10月16日")
            self.hide_toast(page)
            page.screenshot(path=str(self.screenshots / "mobile-390-overview.png"), full_page=True)
            self.assertEqual(errors, [])
            self.assertEqual(external, [])
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
