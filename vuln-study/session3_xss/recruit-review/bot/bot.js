import express from 'express';
import { chromium } from 'playwright';


const app = express();
app.use(express.json());

const APP_BASE = process.env.APP_BASE ?? 'http://gateway:8080';
const ALLOWED_ORIGIN = process.env.ALLOWED_ORIGIN ?? 'http://gateway:8080';
const ADMIN_BOT_TOKEN = process.env.ADMIN_BOT_TOKEN ?? 'local-admin-bot-token';

let visiting = false;


app.get('/health', (_request, response) => {
  response.json({ status: 'ok' });
});


app.post('/visit', async (request, response) => {
  if (visiting) {
    return response.status(429).json({ error: '운영진 봇이 다른 지원서를 검토 중입니다.' });
  }

  let target;
  try {
    target = new URL(request.body.url);
  } catch {
    return response.status(400).json({ error: 'Invalid URL' });
  }

  // 제출된 지원서의 검토 페이지만 방문하도록 제한합니다.
  if (target.origin !== ALLOWED_ORIGIN || !target.pathname.startsWith('/admin/review/')) {
    return response.status(400).json({ error: '검토 페이지 주소만 허용됩니다.' });
  }

  visiting = true;
  let browser;
  try {
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext();
    const page = await context.newPage();

    // 내부 토큰으로 운영진(admin) 세션을 만듭니다.
    // 이때 FLAG가 담긴 쿠키(비 HttpOnly)가 브라우저에 설정됩니다.
    await page.goto(`${APP_BASE}/bot-login?token=${encodeURIComponent(ADMIN_BOT_TOKEN)}`, {
      waitUntil: 'networkidle',
      timeout: 8000,
    });
    // 공격자가 제출한 지원서를 운영진 쿠키 상태로 엽니다.
    await page.goto(target.toString(), { waitUntil: 'domcontentloaded', timeout: 8000 });
    await page.waitForTimeout(2500);

    return response.json({ status: 'visited' });
  } catch (error) {
    console.error(error);
    return response.status(500).json({ error: 'Bot visit failed' });
  } finally {
    visiting = false;
    if (browser) await browser.close();
  }
});


app.listen(3000, '0.0.0.0', () => {
  console.log('운영진 봇이 3000번 포트에서 실행 중입니다.');
});
