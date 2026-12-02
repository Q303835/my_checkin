# -*- coding: utf-8 -*-
"""
任务名称
name: V2EX每日签到
定时规则
cron: 0 7 * * *
"""
import os
import re
import time
import traceback
from datetime import date, datetime

import requests

# ==================== 青龙通知 ====================
def send_notification(title, content):
    """调用青龙自带通知，失败只打印，不中断主流程"""
    print(f"📣 通知: [{title}] {content}")
    try:
        from notify import send
        send(title, content)
    except ImportError:
        print("⚠️ 未找到青龙 notify.py（本地运行可忽略）")
    except Exception as e:
        print(f"❌ 通知发送异常: {e}")


# ==================== Cookie 解析 ====================
def parse_cookie_string(raw):
    """
    把浏览器复制的整段 Cookie 字符串解析成 dict。
    关键修复：PB3_SESSION 的值是带引号的 "2|xxx..."，里面可能含 = 和特殊字符，
    不能用简单的 split('=') 乱切；按 ; 分隔、按第一个 = 切分，并去掉首尾引号。
    """
    cookies = {}
    if not raw:
        return cookies
    # 兼容换行 / ### 分隔的多账号写在一个变量里的情况由外层拆分，这里只处理单账号
    for part in raw.strip().split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name, value = name.strip(), value.strip()
        # 去掉 PB3_SESSION="..." 外层引号，requests 会自己处理
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        if name:
            cookies[name] = value
    return cookies


def get_cookie_list():
    """
    支持多账号，和你 ipdeep 的用法一致：
      V2EX_COOKIE, V2EX_COOKIE_2 ... V2EX_COOKIE_10
    也支持单个变量里用换行 / ### / && 隔开写多个账号。
    返回 [(序号, cookie_dict), ...]
    """
    accounts = []
    for i in range(1, 11):
        key = "V2EX_COOKIE" if i == 1 else f"V2EX_COOKIE_{i}"
        raw = os.environ.get(key) or (os.environ.get("cookie") if i == 1 else None)
        if not raw or not raw.strip():
            continue
        # 一个变量里塞了多个账号
        chunks = re.split(r"\n+|###|&&", raw)
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            d = parse_cookie_string(chunk)
            # V2EX 登录态核心是 PB3_SESSION，没有它一定签不上，直接报出来
            if "PB3_SESSION" not in d:
                print(f"⚠️ 账号 {len(accounts)+1} 的 Cookie 里没有 PB3_SESSION，"
                      f"只有 {list(d.keys())}，很可能只复制了部分 Cookie，登录会失败")
            accounts.append(d)
    return accounts


# ==================== 单账号签到 ====================
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://www.v2ex.com/",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Upgrade-Insecure-Requests": "1",
}

DAILY_URL = "https://www.v2ex.com/mission/daily"
BALANCE_URL = "https://www.v2ex.com/balance"


def get_username(html):
    m = re.search(r'href="/member/([A-Za-z0-9_\-]+)"', html)
    return m.group(1) if m else "未知用户"


def extract_once(html):
    """优先匹配 redeem 专用的 once，页面上其他 once（如登出）不能用"""
    m = re.search(r"/mission/daily/redeem\?once=(\d+)", html)
    if m:
        return m.group(1)
    # 兜底：onclick="location.href = '/mission/daily/redeem?once=12345';"
    m = re.search(r"redeem\?once=(\d+)", html)
    return m.group(1) if m else ""


def extract_streak(html):
    m = re.search(r"连续登录\s*(\d+)\s*天", html)
    return m.group(1) if m else ""


def verify_by_balance(session):
    """
    以 /balance 为准验证今天是否真的签到成功。
    返回 (是否成功, 描述)。这是原脚本最缺的一步：原脚本只看 redeem 链接
    消没消失，链接消失 ≠ 铜币到账。
    """
    try:
        r = session.get(BALANCE_URL, headers=HEADERS, timeout=15)
        html = r.text
        # 例：2026-12-02 07:00:11 +08:00 ... 5 的每日登录奖励 12 铜币
        bonus = re.search(r"(\d+)\s*的每日登录奖励\s*(\d+)\s*铜币", html)
        dates = re.findall(r"(\d{4}-\d{2}-\d{2})\s+\d{2}:\d{2}:\d{2}", html)
        today = date.today().isoformat()
        if bonus and dates and dates[0] == today:
            return True, f"第 {bonus.group(1)} 天签到，+{bonus.group(2)} 铜币"
        if "每日登录奖励" in html and dates and dates[0] == today:
            return True, f"今日已签到（{dates[0]}）"
        # 余额页解析失败时，退回看任务页是否显示已领取
        r2 = session.get(DAILY_URL, headers=HEADERS, timeout=15)
        if "每日登录奖励已领取" in r2.text:
            streak = extract_streak(r2.text)
            return True, f"今日已签到" + (f"，已连续 {streak} 天" if streak else "")
        return False, f"余额页未确认到今日奖励（今天 {today}，余额页最新日期 {dates[0] if dates else '未找到'}）"
    except Exception as e:
        return False, f"验证余额页异常: {e}"


def checkin_one(cookies, idx):
    session = requests.Session()
    session.cookies.update(cookies)
    session.headers.update(HEADERS)
    username = "未知用户"

    for attempt in range(1, 4):
        try:
            print(f"\n--- 账号 {idx} 第 {attempt} 次尝试 ---")
            r = session.get(DAILY_URL, headers=HEADERS, timeout=15)
            print(f"GET /mission/daily -> {r.status_code}，{len(r.text)} 字节")
            html = r.text

            if r.status_code in (403, 429):
                return False, username, f"被 V2EX 限流/拦截（HTTP {r.status_code}），等一会再跑，不要连续重试"

            if "你要查看的页面需要先登录" in html or "Sign in" in html and "/member/" not in html:
                return False, username, "登录失败：Cookie 已失效或不完整，请重新复制 Cookie（见下方说明）"

            username = get_username(html)
            print(f"👤 当前用户: {username}")

            # 已签到
            if "每日登录奖励已领取" in html:
                streak = extract_streak(html)
                ok, detail = verify_by_balance(session)
                msg = f"今日已签到" + (f"，已连续 {streak} 天" if streak else "") + (f"，{detail}" if ok else "")
                return True, username, msg

            once = extract_once(html)
            if not once:
                # 页面上既没有领取按钮也没有已领取，可能是文案变了，打印关键片段方便定位
                snippet = re.sub(r"\s+", " ", html)
                print(f"⚠️ 未找到 once，页面片段: {snippet[snippet.find('mission'):snippet.find('mission')+300]}")
                if "领取今日的登录奖励" in html or "领取" in html and "铜币" in html:
                    return False, username, "页面显示可领取但提取不到 once 参数，V2EX 可能改了页面结构，把日志发我看"
                return False, username, "未找到签到按钮且未显示已领取，可能是 Cookie 失效或页面结构变了"

            print(f"🎯 拿到 once，请求领取...")
            r2 = session.get(f"https://www.v2ex.com/mission/daily/redeem?once={once}",
                             headers={**HEADERS, "Referer": DAILY_URL}, timeout=15)
            print(f"GET /redeem -> {r2.status_code}，{len(r2.text)} 字节")

            # V2EX 老坑：第一次 redeem 常返回“请重新点击一次以领取每日登录奖励”，
            # 必须用新的 once 再请求一次才真正到账。原脚本只请求一次就判失败/成功。
            if "请重新点击一次" in r2.text:
                print("⚠️ V2EX 要求重新点击一次，重新取 once 再领...")
                time.sleep(2)
                r3 = session.get(DAILY_URL, headers=HEADERS, timeout=15)
                once2 = extract_once(r3.text)
                if once2 and once2 != once:
                    session.get(f"https://www.v2ex.com/mission/daily/redeem?once={once2}",
                                headers={**HEADERS, "Referer": DAILY_URL}, timeout=15)
                    time.sleep(1)
                elif "每日登录奖励已领取" in r3.text:
                    pass
                else:
                    print("⚠️ 第二次仍未拿到新 once，继续用余额页验证")

            ok, detail = verify_by_balance(session)
            if ok:
                return True, username, f"签到成功，{detail}"
            # 余额页没确认，可能是 V2EX 延迟，再等 3 秒复核一次
            time.sleep(3)
            ok, detail = verify_by_balance(session)
            if ok:
                return True, username, f"签到成功，{detail}"
            if attempt < 3:
                print(f"⚠️ 第 {attempt} 次未确认到账，3 秒后重试...")
                time.sleep(3)
                continue
            return False, username, f"已请求领取但余额页未确认到账：{detail}"

        except requests.RequestException as e:
            print(f"⚠️ 网络异常: {e}")
            if attempt < 3:
                time.sleep(5)
                continue
            return False, username, f"网络异常: {e}"
        except Exception:
            traceback.print_exc()
            return False, username, "脚本内部异常，见日志"

    return False, username, "重试 3 次仍未成功"


# ==================== 主流程 ====================
if __name__ == "__main__":
    print("---------- V2EX 每日签到开始 ----------")
    accounts = get_cookie_list()
    if not accounts:
        msg = "❌ 未找到 V2EX_COOKIE 环境变量。请在青龙 环境变量 里新建 V2EX_COOKIE，值为浏览器复制的整段 Cookie（必须含 PB3_SESSION）"
        print(msg)
        send_notification("V2EX 配置错误", msg)
    else:
        print(f"共 {len(accounts)} 个账号")
        results = []
        for i, cookies in enumerate(accounts, 1):
            ok, username, detail = checkin_one(cookies, i)
            status = "✅" if ok else "❌"
            line = f"{status} 账号{i} [{username}] {detail}"
            print(line)
            results.append(line)
            if i < len(accounts):
                time.sleep(10)
        summary = "\n".join(results)
        # 汇总只发一条通知，避免多账号刷屏
        title = "签到成功" if all("✅" in r for r in results) else ("签到失败" if all("❌" in r for r in results) else "签到部分成功")
        send_notification(f"V2EX {title}", summary)
    print("---------- V2EX 每日签到结束 ----------")
