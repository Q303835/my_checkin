// -*- coding: utf-8 -*-
const puppeteer = require('puppeteer');
require('dotenv').config();

const COOKIE_ENV = process.env.WHEEL_COOKIE || process.env.COOKIE;
const HEADLESS = (process.env.HEADLESS || 'true').toLowerCase() === 'true';

const delay = (ms) => new Promise(resolve => setTimeout(resolve, ms));
const getRandomRange = (min, max) => Math.random() * (max - min) + min;
const getRandomInt = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;

const PROBE_CHROME_PATHS = [
    '/root/v2ex-max-helper/checkin/chromium/linux_arm-1651443/chrome-linux/chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser'
];

async function run() {
    console.log("---------- NewAPI 真人模拟点击签到开始 ----------");
    if (!COOKIE_ENV) { console.error("❌ 错误: 未找到 COOKIE"); return; }

    const launchOptions = {
        headless: HEADLESS ? 'new' : false,
        args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-blink-features=AutomationControlled'],
        defaultViewport: { width: 1920, height: 1080 }
    };

    const fs = require('fs');
    let foundPath = null;
    for (const path of PROBE_CHROME_PATHS) { if (fs.existsSync(path)) { foundPath = path; break; } }
    if (foundPath) launchOptions.executablePath = foundPath;

    const browser = await puppeteer.launch(launchOptions);

    try {
        const page = await browser.newPage();
        await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36');

        const targetUrl = 'https://newapi.imagic.eu.org/console/personal';
        console.log(`🔗 正在访问目标网站: ${targetUrl}`);
        await page.goto(targetUrl, { waitUntil: 'networkidle2' });
        await delay(3000);

        console.log("🔑 正在注入登录 Cookie...");
        const singleCookie = COOKIE_ENV.split('\n')[0].trim();
        
        // 解析传入的 Cookie 键值对
        for (let item of singleCookie.split(';')) {
            if (item.includes('=')) {
                const [name, value] = item.split('=', 2);
                
                // 重点：同时注入带点和不带点的域名，且强行指定根路径，双保险确保后端能读取到
                await page.setCookie({
                    name: name.trim(),
                    value: value.trim(),
                    domain: 'newapi.imagic.eu.org',
                    path: '/',
                    httpOnly: false,
                    secure: true
                });
                await page.setCookie({
                    name: name.trim(),
                    value: value.trim(),
                    domain: '.imagic.eu.org',
                    path: '/',
                    httpOnly: false,
                    secure: true
                });
            }
        }

        console.log("🔄 刷新页面以应用登录态...");
        await page.reload({ waitUntil: 'networkidle2' });
        await delay(getRandomRange(4000, 6000));

        const pageContent = await page.content();
        if (pageContent.includes('今日已签到')) {
            console.log("🎉 提示：NewAPI 今天已经完成过签到了！");
            await browser.close();
            return;
        }

        console.log("🎯 正在定位 NewAPI【立即签到】按钮...");
        await delay(3000); // 再多稳稳地等 3 秒，确保组件加载完毕

        // 使用更强力的 XPath / 文本匹配，不限标签，只要包含“立即签到”就行
        const elements = await page.$$('button, div, span, a');
        let targetButton = null;
        for (let el of elements) {
            try {
                const text = await page.evaluate(node => node.innerText, el);
                if (text && text.trim() === '立即签到') {
                    // 确保它是一个可见且能点击的节点
                    const isVisible = await el.evaluate(node => {
                        const style = window.getComputedStyle(node);
                        return style && style.display !== 'none' && style.visibility !== 'hidden';
                    });
                    if (isVisible) {
                        targetButton = el;
                        break;
                    }
                }
            } catch (e) {
                // 忽略个别节点失效的报错，继续往下找
            }
        }

        if (!targetButton) {
            if (pageContent.includes('已签到')) {
                console.log("🎉 确认今天已完成签到。");
                await browser.close();
                return;
            }
            throw new Error("未能定位到签到按钮节点");
        }

        await page.evaluate(btn => btn.scrollIntoView({ block: 'center', behavior: 'smooth' }), targetButton);
        await delay(getRandomRange(1500, 2500));

        const box = await targetButton.boundingBox();
        const clickX = box.x + box.width / 2 + getRandomInt(-10, 10);
        const clickY = box.y + box.height / 2 + getRandomInt(-5, 5);

        await page.mouse.move(clickX - 30, clickY - 20);
        await delay(200);
        await page.mouse.move(clickX, clickY);
        await delay(300);
        await page.mouse.down();
        await delay(100);
        await page.mouse.up();

        console.log("🏆 NewAPI 立即签到事件触发成功！");
        await delay(4000);

    } catch (error) {
        console.error("💥 签到异常:", error.message);
        // 这一步至关重要，它能帮你抓拍当时的真实页面
        try { 
            await page.screenshot({ path: 'newapi_error.png', fullPage: true }); 
            console.log("📸 已将当前浏览器画面截屏保存至: newapi_error.png");
        } catch (e) {}
        console.log("---------- NewAPI 模拟点击签到结束 ----------");
    }
}
run();
