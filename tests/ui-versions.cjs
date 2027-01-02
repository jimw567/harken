'use strict';
// Synthetic version fixtures only; no sessions or mutation requests.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), http = require('node:http'), os = require('node:os');
(async () => {
  const server = http.createServer((req,res) => {
    const name = req.url === '/' ? 'index.html' : req.url.slice(1);
    if (!['index.html','app.js','style.css','vendor/marked.js','vendor/purify.js'].includes(name)) return res.writeHead(404).end();
    res.setHeader('Content-Type', name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html');
    res.end(fs.readFileSync(path.resolve(__dirname,'../ui',name)));
  });
  await new Promise(r => server.listen(0,'127.0.0.1',r));
  const home = fs.mkdtempSync(path.join(os.tmpdir(),'harken-versions-'));
  const browser = await chromium.launch({executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',headless:true,args:['--no-sandbox'],env:{...process.env,HOME:home}});
  try {
    const validVersions = ['0.5.0', '0.5.2', '0.5.99', '0.5.2-rc.1+build.4'];
    const invalidVersions = ['0.3.0', '0.4.0', '0.6.0', '1.2.1', '0.1.9', '0.5', '0.5.01', 'v0.5.2', '0.5.2junk', '0.5.2\n', '0.5.2-01', '0.5.2+', '0.5.28446744073709551616', '', null];
    for (const health of [...validVersions, ...invalidVersions].map(server_version => ({server_version, protocol_version:1})).concat([{}, ...[2, '1', true, null].map(protocol_version => ({server_version:'0.5.0', protocol_version}))])) {
      const page = await browser.newPage(); const requests = [];
      await page.route('**/api/**', route => {
        assert.equal(route.request().method(),'GET');
        const name = new URL(route.request().url()).pathname; requests.push(name);
        return route.fulfill({json:name === '/api/health' ? health : name === '/api/threads' ? {threads:[]} : {providers:[]}});
      });
      await page.goto(`http://127.0.0.1:${server.address().port}/#token=synthetic`);
      const compatible = validVersions.includes(health.server_version) && health.protocol_version === 1;
      await page.waitForFunction(() => compatibilityChecked);
      assert.equal(await page.locator('#release-label').textContent(), await page.evaluate(() => `Beta v${UI_VERSION}`));
      await page.locator('#settings-trigger').click();
      await page.locator('#settings-tab-about').click();
      assert.match(await page.locator('#about-ui').textContent(), /0.5.0.*protocol 1/);
      assert.equal(await page.locator('#about-desktop').isVisible(), false);
      if (compatible) assert.equal(await page.locator('#about-compatibility').textContent(), '');
      else {
        assert.match(await page.locator('#notice').textContent(), /version mismatch.*0.5.0[\s\S]*Install matching/);
        assert.equal(requests.includes('/api/threads'), false);
        assert.equal(await page.locator('#send-button').isDisabled(), true);
        const error = await page.evaluate(() => mutationFetch('/api/send',{method:'POST'}).catch(e => e.message));
        assert.match(error, /version mismatch/);
      }
      assert.equal(requests.filter(p=>p==='/api/health').length,1);
      await page.close();
    }
    // Exercise the actual desktop form with a simulated native bridge. No SSH.
    const pairing = await browser.newPage();
    await pairing.addInitScript(() => {
      const secret = 'z'.repeat(43);
      window.pairingAttempts = [];
      window.__TAURI__ = {core:{invoke: async (command, args) => {
        if (command === 'app_info') return {version:'0.5.0', protocol_version:1};
        if (command === 'connect') {
          const expected = [secret, '1000:' + secret][window.pairingAttempts.length];
          window.pairingAttempts.push(args.target === 'user@host.example' && args.token === expected);
          throw new Error('Synthetic connection failure');
        }
        throw new Error('unavailable');
      }}};
    });
    await pairing.goto(`http://127.0.0.1:${server.address().port}/`);
    const field = pairing.locator('#server-token');
    assert(await field.isVisible());
    assert.equal(await field.evaluate(el => el.labels[0].innerText.trim()), 'Harken server token');
    assert.equal(await field.getAttribute('type'), 'password');
    await pairing.locator('#ssh-target').fill('user@host.example');
    for (const prefix of ['', '1000:']) {
      await field.fill(prefix + 'z'.repeat(43));
      await pairing.locator('#connect-button').click();
      await pairing.waitForFunction(() => !document.getElementById('connect-button').disabled);
      assert.equal(await field.inputValue(), '');
      assert(await pairing.evaluate(() => ![document.body.innerText, JSON.stringify(localStorage), JSON.stringify(sessionStorage)].some(s => s.includes('z'.repeat(43)))));
    }
    assert.deepEqual(await pairing.evaluate(() => window.pairingAttempts), [true, true]);
    await pairing.close();
    console.log('PASS: masked desktop token entry, bare and legacy credentials forwarded once and cleared after failure.');
    // Exercise the independent bundled-UI/native-client gate without connecting.
    for (const [version, protocol, compatible] of [
      ['0.5.0', 1, true], ['0.5.2', 1, true], ['0.5.2-rc.1+build.4', 1, true],
      ['0.3.0', 1, false], ['0.4.0', 1, false], ['0.6.0', 1, false], ['1.2.1', 1, false], ['0.5', 1, false],
      ['0.5.01', 1, false], ['0.5.2-01', 1, false], ['0.5.2\n', 1, false],
      ['0.5.2', 2, false], ['0.5.2', '1', false], [null, null, false],
      ['reject', null, false]
    ]) {
      const page = await browser.newPage();
      await page.addInitScript(({version, protocol}) => {
        window.__TAURI__ = {core:{invoke: async command => {
          if (command !== 'app_info' || version === 'reject') throw new Error('unavailable');
          return {version, protocol_version:protocol};
        }}};
      }, {version, protocol});
      await page.goto(`http://127.0.0.1:${server.address().port}/`);
      await page.waitForFunction(() => !document.getElementById('about-desktop').textContent.includes('checking'));
      const error = await page.evaluate(() => desktopVersionError);
      assert.equal(Boolean(error), !compatible, `${version} / ${protocol}`);
      if (!compatible) {
        assert.match(error, /version mismatch/);
        assert.match(await page.evaluate(() => invoke('model_select', {}).catch(e => e.message)), /version mismatch/);
      }
      await page.close();
    }
    console.log('PASS: patch compatibility; native/UI/server major, minor, protocol and malformed-version gates; About and blocked mutations.');
  } finally { await browser.close(); await new Promise(r=>server.close(r)); }
})().catch(error=>{console.error(error);process.exitCode=1;});
