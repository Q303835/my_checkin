#!/usr/bin/env node
/**
 * 任务名称
 * name: BTschool每日签到
 * 定时规则
 * cron: 3 7 * * *
 */


const fs = require("node:fs"); 
const path = require("node:path"); 
const { spawnSync } = require("node:child_process"); 

// 修改点 1：调整默认的 BASE_URL 和相关的环境变量前缀为 BTSCHOOL
const BASE_URL = (process.env.BTSCHOOL_BASE_URL || "https://pt.btschool.club").replace(/\/+$/, "");
const COOKIE_ENV = (process.env.BTSCHOOL_COOKIE || "").trim();
const USER_AGENT =
  process.env.BTSCHOOL_USER_AGENT ||
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36";
const NOTIFY_ENABLED = !/^(0|false|off|no)$/i.test(process.env.BTSCHOOL_NOTIFY || "true");

// 修改点 2：根据 BTSchool 常见的文案进行调整（若站点前端有改动，可在此微调正则表达式匹配的文本）
const TEXT_LOGIN = "登录"; 
const TEXT_SIGNED = "已经签到"; // BTSchool 常见已签到提示
const TEXT_SIGN_ENTRY = "每日签到"; 
const NOTIFY_TITLE = "BTSchool 签到";

if (!COOKIE_ENV) {
  console.error("Missing env: BTSCHOOL_COOKIE");
  process.exit(1); 
}

const cookieList = COOKIE_ENV
  .split(/\r?\n|&/) 
  .map((item) => item.trim()) 
  .filter(Boolean); 

function buildHeaders(cookie, referer = `${BASE_URL}/`) {
  return {
    Cookie: cookie, 
    "User-Agent": USER_AGENT, 
    Referer: referer, 
    Accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", 
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8", 
    "Cache-Control": "no-cache", 
    Pragma: "no-cache", 
  };
}

async function fetchText(pathname, cookie, referer) {
  const url = pathname.startsWith("http") ? pathname : `${BASE_URL}${pathname}`; 
  const response = await fetch(url, {
    method: "GET", 
    headers: buildHeaders(cookie, referer), 
    redirect: "follow", 
  });

  return {
    url: response.url, 
    status: response.status, 
    text: await response.text(), 
  };
}

function parsePage(html) {
  const title = html.match(/<title>([^<]+)<\/title>/i)?.[1]?.trim() || "";
  const username = html.match(/userdetails\.php\?id=\d+"[^>]*><b>([^<]+)<\/b>/i)?.[1]?.trim() || "";
  const bonus = html.match(/mybonus\.php">[^<]+<\/a>\]:\s*([\d,.]+)/i)?.[1]?.replace(/,/g, "") || "";
  
  // 更新匹配逻辑：只要是 action=addbonus 的链接就提取里面的文本，并用 replace 清除内部的 HTML 标签
  const attendanceLabel =
    html.match(/index\.php\?action=addbonus[^>]*>(.*?)<\/a>/i)?.[1]?.replace(/<[^>]+>/g, '').trim() ||
    html.match(/<span[^>]*>(已经签到[^<]*)<\/span>/i)?.[1]?.trim() || 
    html.match(/已经签到/i)?.[0] || // 增加一个保底的已签到匹配
    ""; 

  return {
    title,
    username,
    bonus: bonus ? Number(bonus) : null,
    attendanceLabel,
    isLoggedIn: /userdetails\.php\?id=\d+/i.test(html),
    isLoginPage:
      /takelogin\.php/i.test(html) ||
      /login\.php\?returnto=/i.test(html) ||
      title.includes(TEXT_LOGIN),
  };
}

function formatBonus(value) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(1) : "unknown"; 
}

function formatTimestamp(date = new Date()) {
  const pad = (num) => String(num).padStart(2, "0"); 
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`; 
}

function formatAccountName(index, username) {
  return username ? `账号${index + 1}(${username})` : `账号${index + 1}`; 
}

function summarizeState(prefix, state) {
  const parts = []; 
  if (state.username) parts.push(`用户=${state.username}`); 
  if (state.attendanceLabel) parts.push(`签到=${state.attendanceLabel}`); 
  if (typeof state.bonus === "number") parts.push(`魔力=${formatBonus(state.bonus)}`); 
  return `${prefix}${parts.length ? " " + parts.join(", ") : ""}`; 
}

function detectSigned(label) {
  return label.includes(TEXT_SIGNED) || label.includes("已签到"); 
}

function detectNeedSign(label) {
  return label.includes(TEXT_SIGN_ENTRY) || label.includes("签到");
}

function resolveExistingFile(candidates) {
  const seen = new Set(); 
  for (const candidate of candidates) {
    if (!candidate) continue; 
    const normalized = path.resolve(candidate); 
    if (seen.has(normalized)) continue; 
    seen.add(normalized); 
    if (fs.existsSync(normalized) && fs.statSync(normalized).isFile()) {
      return normalized; 
    }
  }
  return null; 
}

function getSendNotifyPath() {
  return resolveExistingFile([
    process.env.SEND_NOTIFY_PATH, 
    path.join(__dirname, "sendNotify.js"), 
    path.join(process.cwd(), "sendNotify.js"), 
    "/ql/data/scripts/sendNotify.js", 
    "/ql/scripts/sendNotify.js", 
  ]);
}

function getNotifyPyPath() {
  return resolveExistingFile([
    process.env.NOTIFY_PY_PATH, 
    path.join(__dirname, "notify.py"), 
    path.join(process.cwd(), "notify.py"), 
    "/ql/data/scripts/notify.py", 
    "/ql/scripts/notify.py", 
  ]);
}

async function sendBySendNotify(title, content, sendNotifyPath) {
  const mod = require(sendNotifyPath); 
  const sender =
    mod?.sendNotify || 
    mod?.default?.sendNotify || 
    (typeof mod?.default === "function" ? mod.default : null) || 
    (typeof mod === "function" ? mod : null); 

  if (typeof sender !== "function") {
    throw new Error(`sendNotify.js found but no sendNotify export: ${sendNotifyPath}`); 
  }

  await sender(title, content); 
  return `sendNotify.js (${sendNotifyPath})`; 
}

function sendByNotifyPy(title, content, notifyPyPath) {
  const pythonCandidates = [
    process.env.PYTHON_PATH, 
    "python3", 
    "python", 
  ].filter(Boolean); 

  for (const pythonCmd of pythonCandidates) {
    const result = spawnSync(pythonCmd, [notifyPyPath, title, content], {
      encoding: "utf8", 
      stdio: "inherit", 
    });

    if (!result.error && result.status === 0) {
      return `notify.py (${notifyPyPath})`; 
    }
  }

  throw new Error(`notify.py execution failed: ${notifyPyPath}`); 
}

async function sendNotification(title, content) {
  if (!NOTIFY_ENABLED) {
    console.log("Notification skipped: BTSCHOOL_NOTIFY disabled");
    return; 
  }

  const errors = []; 
  const sendNotifyPath = getSendNotifyPath(); 
  if (sendNotifyPath) {
    try {
      const method = await sendBySendNotify(title, content, sendNotifyPath); 
      console.log(`Notification sent via ${method}`); 
      return; 
    } catch (error) {
      errors.push(error instanceof Error ? error.message : String(error)); 
    }
  }

  const notifyPyPath = getNotifyPyPath(); 
  if (notifyPyPath) {
    try {
      const method = sendByNotifyPy(title, content, notifyPyPath); 
      console.log(`Notification sent via ${method}`); 
      return; 
    } catch (error) {
      errors.push(error instanceof Error ? error.message : String(error)); 
    }
  }

  if (errors.length) {
    console.error(`Notification failed: ${errors.join(" | ")}`); 
    return; 
  }

  console.log("Notification skipped: sendNotify.js / notify.py not found"); 
}

async function runOne(cookie, index) {
  const tag = `账号${index + 1}`; 

  const home = parsePage((await fetchText("/", cookie)).text); 
  if (home.isLoginPage || !home.isLoggedIn) {
    throw new Error(`${tag}: cookie 已失效或已过期`); 
  }

  console.log(summarizeState(`${tag} 签到前:`, home)); 
  const accountName = formatAccountName(index, home.username); 

  // 判断如果首页能解析出已签到，直接返回
  if (detectSigned(home.attendanceLabel) || home.attendanceLabel.includes("退场")) {
    return {
      tag, 
      accountName, 
      username: home.username, 
      status: "already_signed", 
      message: `${accountName}：今日已签到，当前魔力 ${formatBonus(home.bonus)}`, 
    };
  }

  if (!detectNeedSign(home.attendanceLabel)) {
    throw new Error(`${accountName}：未识别到签到入口，当前状态：${home.attendanceLabel || "missing"}`); 
  }

  // 修改点 4：BTSchool 的签到通常是一个带有特定 action 的请求
  const attendanceResp = await fetchText("/index.php?action=addbonus", cookie, `${BASE_URL}/`);
  const attendance = parsePage(attendanceResp.text); 

  if (attendance.isLoginPage || !attendance.isLoggedIn) {
    throw new Error(`${accountName}：访问签到页后跳转到了登录页`); 
  }

  console.log(summarizeState(`${tag} 签到后:`, attendance)); 

  // 再次验证页面状态（如果接口返回跳转回首页）
  const finalHomeResp = await fetchText("/", cookie, `${BASE_URL}/`);
  const finalHome = parsePage(finalHomeResp.text);

  if (detectSigned(finalHome.attendanceLabel) || finalHome.bonus > home.bonus) {
    const gained =
      typeof finalHome.bonus === "number" && typeof home.bonus === "number"
        ? (finalHome.bonus - home.bonus).toFixed(1)
        : null; 

    return {
      tag, 
      accountName, 
      username: finalHome.username || home.username, 
      status: "sign_success", 
      message:
        gained !== null
          ? `${accountName}：✅签到成功，魔力 +${gained}，当前 ${formatBonus(finalHome.bonus)}` 
          : `${accountName}：✅签到成功`, 
    };
  }

  throw new Error(`${accountName}：签到后页面没有返回已签到状态，可能签到失败`); 
}

function buildNotificationTitle(results) {
  const successCount = results.filter((item) => item.status === "sign_success").length; 
  const alreadyCount = results.filter((item) => item.status === "already_signed").length; 
  const failCount = results.filter((item) => item.status === "failed").length; 
  const total = results.length; 

  let title = NOTIFY_TITLE; 
  if (failCount > 0) {
    title = `${NOTIFY_TITLE}异常`; 
  } else if (successCount > 0 && alreadyCount === 0) {
    title = `${NOTIFY_TITLE}成功`; 
  } else if (successCount === 0 && alreadyCount > 0) {
    title = `${NOTIFY_TITLE}今日已签到`; 
  } else {
    title = `${NOTIFY_TITLE}完成`; 
  }

  if (total > 1) {
    title += `（成功${successCount}，已签${alreadyCount}，失败${failCount}）`; 
  }

  return title; 
}

function buildNotificationContent(results) {
  const successCount = results.filter((item) => item.status === "sign_success").length; 
  const alreadyCount = results.filter((item) => item.status === "already_signed").length; 
  const failCount = results.filter((item) => item.status === "failed").length; 
  const lines = [
    `时间：${formatTimestamp()}`, 
    `统计：共 ${results.length} 个账号，签到✅成功 ${successCount} 个，今日已签 ${alreadyCount} 个，❌失败 ${failCount} 个`, 
    "", 
    "详情：", 
    ...results.map((item, index) => `${index + 1}. ${item.message}`), 
  ];

  return lines.join("\n"); 
}

async function main() {
  const results = []; 
  let failed = false; 

  for (let i = 0; i < cookieList.length; i += 1) {
    try {
      const result = await runOne(cookieList[i], i); 
      results.push(result); 
      console.log(result.message); 
    } catch (error) {
      failed = true; 
      const message = error instanceof Error ? error.message : String(error); 
      results.push({
        tag: `账号${i + 1}`, 
        accountName: `账号${i + 1}`, 
        status: "failed", 
        message, 
      });
      console.error(message); 
    }
  }

  const summaryLines = results.map((item) => `- ${item.message}`); 
  if (summaryLines.length) {
    console.log("\n汇总:"); 
    for (const line of summaryLines) {
      console.log(line); 
    }
  }

  const title = buildNotificationTitle(results); 
  const content = buildNotificationContent(results); 
  await sendNotification(title, content); 

  if (failed) {
    process.exitCode = 1; 
  }
}

main().catch((error) => {
  console.error(error instanceof Error ? error.stack || error.message : String(error)); 
  process.exit(1); 
});
