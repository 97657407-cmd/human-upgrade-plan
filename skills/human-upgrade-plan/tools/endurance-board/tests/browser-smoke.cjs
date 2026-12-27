/* Optional browser acceptance, using Node Playwright only during development. */
const {chromium} = require('playwright');
const {spawn} = require('node:child_process');
const {mkdtemp, readFile, rm} = require('node:fs/promises');
const {tmpdir} = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');

async function main() {
  const temp = await mkdtemp(path.join(tmpdir(), 'endurance-browser-'));
  let server, browser;
  try {
    server = spawn(process.env.ENDURANCE_TEST_PYTHON || 'python',
      ['-B','-X','utf8','server.py','--port','0','--no-browser','--data-dir',temp],
      {cwd: root, windowsHide:true});
    const base = await new Promise((resolve,reject) => {
      let output = '';
      const timer = setTimeout(() => reject(Error('Server did not start')), 10000);
      server.on('error', reject);
      server.on('exit', code => reject(Error('Server exited: ' + code)));
      server.stdout.on('data', chunk => {
        output += chunk.toString();
        const match = output.match(/http:\/\/127\.0\.0\.1:\d+/);
        if (match) {clearTimeout(timer); resolve(match[0]);}
      });
    });
    browser = await chromium.launch({channel: 'chrome', headless:true});
    for (const [width,height] of [[1440,1000],[390,844]]) {
      const context = await browser.newContext({viewport:{width,height}, acceptDownloads:true});
      const page = await context.newPage();
      const errors=[], external=[];
      page.on('pageerror', e=>errors.push(String(e)));
      page.on('request', r=>{if (!r.url().startsWith(base) && !r.url().startsWith('blob:')) external.push(r.url());});
      const click = (action,scope='') => page.locator(scope+'[data-action="'+action+'"]').first().click();
      const data = () => click('open-data','.header-actions ');
      const modal = page.locator('#modal');
      const closed = () => modal.waitFor({state:'hidden'});
      const state = () => page.evaluate(async()=>await (await fetch('/api/state?mode=demo&date=2026-10-16')).json());
      await page.goto(base, {waitUntil:'networkidle'});
      await data(); await click('switch-mode','#modal '); await closed();
      await page.locator('#mode-pill').filter({hasText:'演示'}).waitFor();
      const before = await state();
      const plan = {kind:'endurance-board-plan',schema_version:1,mode:'demo',timezone:'Asia/Shanghai',
        plans:[{id:'exchange-browser-'+width,revision:1,date:'2026-10-16',time:'17:00',
          type:'run',title:'Browser demo '+width,purpose:'Synthetic example',minutes:20,
          blocks:[{part:'main',minutes:20,notes:'Easy test',exercises:[]}]}]};
      const upload = async () => {
        await data();
        // Real click opens OS file selection intercepted by Playwright.
        const chooser = page.waitForEvent('filechooser');
        await click('pick-plan-file','#modal ');
        await (await chooser).setFiles({name:'plan.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(plan))});
        await modal.getByText('训练计划交换 v1',{exact:false}).waitFor();
      };
      await upload();
      assert.equal((await state()).week.planned_count,before.week.planned_count);
      await modal.locator('.exchange-diff > summary').click();
      assert.equal(await modal.locator('.exchange-pair > div').count(),2);
      assert.ok((await modal.locator('.exchange-pair').innerText()).includes(plan.plans[0].title));
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      await click('confirm-import','#modal '); await closed();
      await page.waitForFunction(async n=>(await (await fetch('/api/state?mode=demo&date=2026-10-16')).json()).week.planned_count===n,before.week.planned_count+1);
      await upload(); assert.equal(await modal.locator('[data-action="confirm-import"]').isDisabled(),true);
      await click('discard-preview','#modal '); await closed();
      await page.locator('.main-nav [data-tab="1"]').click();
      const feedback = page.locator('[data-action="open-feedback"][data-plan-id="'+plan.plans[0].id+'"]').first();
      await feedback.click();
      await modal.locator('[name="minutes"]').fill('18');
      await modal.locator('[name="rpe"]').fill('4');
      await modal.locator('[name="notes"]').fill('synthetic private note');
      await modal.getByRole('button',{name:'保存反馈'}).click(); await closed();
      await page.waitForFunction(async n=>(await (await fetch('/api/state?mode=demo&date=2026-10-16')).json()).week.actual_minutes===n,before.week.actual_minutes+18);
      await page.locator('.main-nav [data-tab="2"]').click();
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      await data(); await click('open-week-summary','#modal ');
      assert.equal(await modal.locator('input[value=notes]').isChecked(),false);
      const download = page.waitForEvent('download');
      await click('confirm-week-summary','#modal ');
      const summary = JSON.parse(await readFile(await (await download).path(),'utf8'));
      assert.equal(summary.start,'2026-10-12');
      assert.equal(summary.totals.actual_minutes,before.week.actual_minutes+18);
      assert.equal(summary.activities.some(a=>'notes' in a),false);
      assert.equal('profile' in summary,false);
      assert.equal('checkins' in summary,false);
      assert.equal(errors.length,0,errors.join('\n'));
      assert.equal(external.length,0,external.join('\n'));
      await context.close();
      console.log('PASS: '+width+'px plan preview, confirm, duplicate, feedback, review, minimized export');
    }
  } finally {
    if (browser) await browser.close();
    if (server && server.exitCode===null) {server.kill(); await new Promise(resolve=>server.once('exit',resolve));}
    await rm(temp,{recursive:true,force:true});
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});


