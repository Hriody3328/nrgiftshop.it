/**
 * Lighthouse CI puppeteerScript (collect.puppeteerScript in lighthouserc.json).
 *
 * LHCI runs this before each URL with the same browser. For /portal/ URLs the script logs in as
 * the e2e owner; for public URLs it clears the cookies so those pages are audited anonymously.
 * Credentials come from E2E_OWNER_EMAIL / E2E_OWNER_PASSWORD (local dev / CI only).
 *
 * @param {import('puppeteer').Browser} browser
 * @param {{url: string, options: object}} context
 */
module.exports = async (browser, context) => {
  const origin = new URL(context.url).origin;
  const page = await browser.newPage();
  try {
    const client = await page.createCDPSession();
    await client.send('Network.clearBrowserCookies');
    if (!new URL(context.url).pathname.startsWith('/portal/')) return;

    const email = process.env.E2E_OWNER_EMAIL;
    const password = process.env.E2E_OWNER_PASSWORD;
    if (!email || !password) {
      throw new Error('Set E2E_OWNER_EMAIL and E2E_OWNER_PASSWORD for the portal Lighthouse run.');
    }
    await page.goto(`${origin}/accounts/login/`, { waitUntil: 'networkidle0' });
    await page.type("input[name='login']", email);
    await page.type("input[name='password']", password);
    await Promise.all([
      page.waitForNavigation({ waitUntil: 'networkidle0' }),
      page.click("form button[type='submit']"),
    ]);
    if (new URL(page.url()).pathname.startsWith('/accounts/login')) {
      throw new Error(`Portal login failed for ${email}`);
    }
  } finally {
    await page.close();
  }
};
