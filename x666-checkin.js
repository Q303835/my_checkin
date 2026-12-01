// -*- coding: utf-8 -*-
const puppeteer = require('puppeteer');
const https = require('https'); 
require('dotenv').config(); 

const COOKIE_ENV = process.env.WHEEL_COOKIE || process.env.COOKIE;
const HEADLESS = (process.env.HEADLESS || 'true').toLowerCase() === 'true';
const TARGET_URL = 'https://up.x666.me/';

const TG_BOT_TOKEN = '8847686339:AAF1WB-ldmTSdqTKNx724A3D_wjbofSqmg4';
const TG_CHAT_ID = '8474430272';

function sendTelegramMessage(text) {
    return new Promise((resolve) => {
        if (!TG_BOT_TOKEN || !TG_CHAT_ID || TG_BOT_TOKEN.includes('你的')) {
            console.log("⚠️ 未配置有效的 Telegram 机器人参数，跳过推送。");
            return resolve();
        }
        const data = JSON.stringify({
            chat_id: TG_CHAT_ID,
            text: `🤖 <b>【薄荷公益站大转盘签到助手】--oracle圣何塞</b>\n\n${text}`,
            parse_mode: 'HTML'
        });
        const options = {
            hostname: 'api.telegram.org',
            port: 443,
            path: `/bot${TG_BOT_TOKEN}/sendMessage`,
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Content-Length': Buffer.byteLength(data)
            },
            timeout: 8000
        };
        const req = https.request(options, (res) => {
            res.on('data', () => {});
            res.on('end', () => { resolve(); });
        });
        req.on('error', (error) => { resolve(); });
        req.write(data);
        req.end();
    });
}

const delay = (ms) => new Promise(resolve => setTimeout(resolve, ms));
const getRandomRange = (min, max) => Math.random() * (max - min) + min;
const getRandomInt = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;

async function run() {
    console.log("---------- 大转盘模拟点击签到任务开始 ----------");
    if (!COOKIE_ENV) {
        await sendTelegramMessage("❌ <b>签到失败</b>\n原因：未在环境变量中找到有效的配置 Cookie。");
        return;
    }

    const launchOptions = {
        headless: HEADLESS ? 'new' : false,
        args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-blink-features=AutomationControlled'],
        defaultViewport: { width: 1920, height: 1080 }
    };

    const fs = require('fs');
    let foundPath = null;
    const PROBE_CHROME_PATHS = [
        '/root/v2ex-max-helper/checkin/chromium/linux_arm-1651443/chrome-linux/chrome',
        '/root/v2ex-max-helper/checkin/chrome/linux_arm-150.0.7871.24/chrome-linux64/chrome',
        '/usr/bin/chromium',
        '/usr/bin/chromium-browser'
    ];
    for (const path of PROBE_CHROME_PATHS) { if (fs.existsSync(path)) { foundPath = path; break; } }
    if (foundPath) launchOptions.executablePath = foundPath;

    const browser = await puppeteer.launch(launchOptions);

    try {
        const page = await browser.newPage();
        await page.evaluateOnNewDocument(() => { Object.defineProperty(navigator, 'webdriver', { get: () => undefined }); });
        await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36');

        await page.goto(TARGET_URL, { waitUntil: 'networkidle2' });
        await delay(2000);

        const singleCookie = COOKIE_ENV.split('\n')[0].trim();
        for (let item of singleCookie.split(';')) {
            if (item.includes('=')) {
                const [name, value] = item.split('=', 2);
                await page.setCookie({ name: name.trim(), value: value.trim(), domain: '.x666.me', path: '/' });
            }
        }

        await page.reload({ waitUntil: 'networkidle2' });
        await delay(3000);

        // 1. 进来先检查是不是早就签过了
        let pageContent = await page.content();
        if (pageContent.includes('已转动') || pageContent.includes('今天已签')) {
            console.log("🎉 提示：今天似乎已经完成过大转盘签到了！");
            await sendTelegramMessage("⚪ <b>今日提示</b>\n检测到今天已经通过手动或脚本完成过大转盘签到了，跳过点击。");
            await browser.close();
            return;
        }

        const spinButton = await page.$('#spinButton');
        if (!spinButton) throw new Error("未能找到 #spinButton 元素");

        await page.evaluate(() => { const btn = document.querySelector('#spinButton'); if (btn) btn.scrollIntoView({ block: 'center', behavior: 'smooth' }); });
        await delay(2000);

        const boundingBox = await spinButton.boundingBox();
        const clickX = boundingBox.x + boundingBox.width / 2 + getRandomInt(-15, 15);
        const clickY = boundingBox.y + boundingBox.height / 2 + getRandomInt(-8, 8);

        await page.mouse.move(clickX - 50, clickY - 30);
        await delay(300);
        await page.mouse.move(clickX, clickY);
        await delay(400);

        await page.mouse.down();
        await delay(100);
        await page.mouse.up();
        console.log("🖱️ 物理点击事件触发成功，开始第一轮长延迟等待...");

        // 🎯 延长等待：点击完后先稳稳等 12 秒让转盘停下
        await delay(12000);

        // 🔄 第一轮刷新确认
        console.log("🔄 正在执行第一轮刷新页面以捕获结果...");
        await page.reload({ waitUntil: 'networkidle2' });
        await delay(4000);

        pageContent = await page.content();
        let isSigned = pageContent.includes('已转动') || pageContent.includes('今天已签');

        // 🔄 兜底机制：如果第一轮没检测到，启动第二轮长延迟刷新
        if (!isSigned) {
            console.log("⚠️ 第一轮未捕获到状态更新，可能后端延迟，正在进行第二轮兜底刷新...");
            await delay(8000); // 额外再给网页 8 秒的同步缓冲时间
            await page.reload({ waitUntil: 'networkidle2' });
            await delay(4000);
            pageContent = await page.content();
            isSigned = pageContent.includes('已转动') || pageContent.includes('今天已签');
        }

        // 📢 最终结果判定
        if (isSigned) {
            console.log("甲骨文圣何塞🏆 签到状态最终确认：成功！");
            await sendTelegramMessage("✅ <b>大转盘签到成功！</b>\n脚本已模拟真人完成点击，且页面状态已成功刷新确认为【已签到】。");
        } else {
            // 如果两轮刷新后依然失败，强行留下一张现场截图方便你排查原因
            try {
                await page.screenshot({ path: 'wheel_final_check.png', fullPage: true });
                console.log("📸 已保存最终确认期的现场截图至 wheel_final_check.png");
            } catch (se) {}
            
            throw new Error("点击已触发，但经历两轮高延迟刷新后状态仍显示未签到，请留意 Cookie 是否过期或网页改版。");
        }

    } catch (error) {
        console.error("💥 甲骨文圣何塞签到异常:", error.message);
        await sendTelegramMessage(`💥 <b>运行异常告警</b>\n原因：<code>${error.message}</code>`);
    } finally {
        await browser.close();
        console.log("---------- 大转盘模拟点击签到任务结束 ----------");
    }
}

run();