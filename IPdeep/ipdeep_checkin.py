# -*- coding: utf-8 -*-
"""
任务名称
name: IPDeep签到+抽奖
定时规则
cron: 5 8 * * *

逻辑：
  1. 每天先点 lucky-wheel 页的“立即签到”（+10 积分，第 3/7/13/20/30 天有额外奖励）
  2. 每满 IPDEEP_DRAW_EVERY_DAYS（默认 10 天）抽一次：第 10/20/30 天抽奖，
     其他天只签到不抽奖，一个月大约抽 3 次；
     抽奖前会先读“我的总积分”，每 20 积分抽 1 次，抽到只剩
     IPDEEP_DRAW_KEEP_POINTS（默认 0）为止，单次运行最多抽
     IPDEEP_DRAW_MAX_PER_RUN（默认 20）次。
  3. 不到抽奖日、或积分不够 20 分时，只签到不抽奖。
  4. 签到部分和 ipdeep_checkin.py 完全一样（2026-12-01 已验证通过的那版）：
     Cookie 按原样写 domain=.ipdeep.cn，localStorage 写 access_token +
     userInfo，原生 click 点签到，点完抓 el-message 提示气泡。
     前置条件：先关注 IPDeep 微信服务号，否则服务端拦签到。

环境变量：
  IPDEEP_COOKIE            必填，和签到版一样
  IPDEEP_TOKEN             可选，只填 JWT 本身
  IPDEEP_DRAW_ENABLED      默认 true，设 false 则只签到不抽奖
  IPDEEP_DRAW_EVERY_DAYS   默认 10，每签到这个天数抽一次（第 10/20/30 天）
  IPDEEP_DRAW_MAX_PER_RUN  默认 20，单次运行最多抽几次
  IPDEEP_DRAW_KEEP_POINTS  默认 0，抽完至少留多少分不抽
  IPDEEP_DRAW_INTERVAL_SEC 默认 15，两次抽奖之间的等待秒数（实际每次还会再随机多等 0-5 秒，间隔不固定，看着不像机器）
  HEADLESS                 默认 true
"""
# ⚠️ 前置条件（2026-12-01 实测）：签到前必须先关注 IPDeep 微信服务号，
# 否则 SignIn 接口返回“请关注微信服务号后再进行签到”，浏览器里点也一样失败，
# 只会弹一个提示气泡，页面状态不变。关注方法：自己浏览器打开 IPDeep 概览页，
# 找到“关注第三方账号领取福利”那张卡，微信扫里面的服务号二维码关注并绑定，
# 关注后再跑这个脚本。脚本点完会抓提示气泡并打印，方便确认是不是这个原因。
import os
import re
import json
import random
import time
import traceback
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # 兼容青龙面板，如果没装这个库就默默跳过

# 环境变量获取
# IPDEEP_COOKIE: 在已登录的 Chrome 里按 F12 -> Application -> Cookies
# -> user.ipdeep.cn，把所有 Cookie 复制成一行，用 ; 分隔
# 也可以在控制台执行 document.cookie 复制
cookie_env = os.environ.get("IPDEEP_COOKIE") or os.environ.get("COOKIE")
# 也可以直接只填 JWT 本身，不用整段 Cookie：
token_env = os.environ.get("IPDEEP_TOKEN")
# 可选：如果 IPDeep 登录态存在 localStorage 里（而不是 Cookie），
# 在青龙再加一个变量 IPDEEP_LOCALSTORAGE，值是 JSON，例如：
# {"token": "xxx", "userInfo": "{...}"}
# key 名以你浏览器 Application -> Local Storage 里实际看到的为准
localstorage_env = os.environ.get("IPDEEP_LOCALSTORAGE")
headless = os.environ.get("HEADLESS", "true").lower() == "true"

DRAW_ENABLED = os.environ.get("IPDEEP_DRAW_ENABLED", "true").lower() == "true"
DRAW_EVERY_DAYS = int(os.environ.get("IPDEEP_DRAW_EVERY_DAYS", "10") or 10)
DRAW_MAX_PER_RUN = int(os.environ.get("IPDEEP_DRAW_MAX_PER_RUN", "20") or 20)
DRAW_KEEP_POINTS = int(os.environ.get("IPDEEP_DRAW_KEEP_POINTS", "0") or 0)
DRAW_INTERVAL_SEC = int(os.environ.get("IPDEEP_DRAW_INTERVAL_SEC", "15") or 15)

URL = "https://user.ipdeep.cn/lucky-wheel"

# 全局变量记录执行状态
TASK_STATUS = {
    "sign": "未执行",
    "points": "未知",
    "checkin_days": "未知",
    "draw": "未执行",
    "draw_count": 0,
    "prizes": [],
}

# 全局变量存储用户名 / 积分
IPDEEP_USER = "未知用户"

# ==================== 青龙通知模块引入 ====================
def send_notification(title, content):
    """
    调用青龙面板自带的通知系统
    """
    global IPDEEP_USER
    full_title = f"IPDeep - [{IPDEEP_USER}] - {title}"
    print(f"📣 尝试发送通知: [{full_title}] {content}")
    send = None
    try:
        from notify import send
    except ImportError:
        pass
    if send is None:
        # 直接 import 找不到：V2EX 在它那个面板上能直接找到，IPDeep 在这个
        # 面板上找不到，说明两个任务跑的环境不一样（面板不同，或任务命令的
        # 工作目录不同）。先试几个常见位置，再在 /ql 下面按深度搜一遍 notify.py。
        import sys
        import glob
        _script_dir = os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else ''
        candidates = ["/ql/shell", "/ql/data/shell", "/ql/scripts",
                      "/ql/data/scripts", "/ql/data", "/ql",
                      _script_dir, os.getcwd()]
        for _p in candidates:
            if _p and os.path.isdir(_p) and _p not in sys.path:
                sys.path.append(_p)
        try:
            from notify import send
        except ImportError:
            send = None
    if send is None:
        try:
            import sys
            import glob
            found = []
            for _pat in ("/ql/*/notify.py", "/ql/*/*/notify.py", "/ql/*/*/*/notify.py"):
                found.extend(glob.glob(_pat))
            for _f in found:
                _d = os.path.dirname(_f)
                if _d not in sys.path:
                    sys.path.insert(0, _d)
                try:
                    from notify import send
                    print(f"🔔 在 {_f} 找到 notify.py，已加载")
                    break
                except ImportError:
                    send = None
                    continue
        except Exception:
            pass
    if send is None:
        print("⚠️ 未找到青龙 notify.py 模块，通知没发出去，但签到本身不受影响。")
        try:
            import sys
            print(f"🔎 诊断：工作目录={os.getcwd()}，脚本目录={_script_dir if '_script_dir' in dir() else ''}")
            print(f"🔎 诊断：sys.path={sys.path}")
            print(f"🔎 诊断：/ql/shell 存在={os.path.isdir('/ql/shell')}，"
                  f"/ql/data/scripts 存在={os.path.isdir('/ql/data/scripts')}")
        except Exception:
            pass
        return
    try:
        import notify as _notify
        print(f"🔔 notify.py 位置: {_notify.__file__}")
    except Exception:
        pass
    try:
        send(full_title, content)
        print("✅ 青龙通知发送成功！")
    except Exception as e:
        print(f"❌ 发送通知时发生异常: {str(e)}")
# ========================================================


# ==================== 多账号支持 ====================
# 一个账号一个环境变量：
#   账号1：IPDEEP_COOKIE（或 IPDEEP_TOKEN，只填 JWT）
#   账号2：IPDEEP_COOKIE_2（或 IPDEEP_TOKEN_2）
#   账号3：IPDEEP_COOKIE_3 ... 最多到 _10
# 也可以把多个账号写进同一个变量，用换行 / ### / & 分隔（Cookie 里本身没有
# 这三种分隔符，userInfo 是 URL 编码过的，也不会含 &，拆分是安全的）。
# 每个账号单独开一个浏览器跑，跑完就关，账号之间不串登录态；账号之间默认
# 停 IPDEEP_ACCOUNT_INTERVAL_SEC（默认 10）秒。
# 注意：每个账号都要自己关注 IPDeep 微信服务号，否则那个号签到会被拦。
CURRENT_ACCOUNT_RAW = None  # 当前账号的 Cookie 原始串（循环时设置）
CURRENT_TOKEN = ""          # 当前账号的 JWT（Token 方式提供时设置）
ACCOUNT_INTERVAL_SEC = int(os.environ.get("IPDEEP_ACCOUNT_INTERVAL_SEC", "10") or 10)


def _split_multi(raw):
    raw = (raw or "").strip()
    if not raw:
        return []
    if "\n" in raw:
        return [p.strip() for p in raw.splitlines() if p.strip()]
    if "###" in raw:
        return [p.strip() for p in raw.split("###") if p.strip()]
    if raw.count("accessCookieToken=") > 1:
        return [p.strip() for p in raw.split("&") if p.strip()]
    return [raw]


def _account_label(cookie_raw, token):
    tk = (token or "").strip()
    if not tk and cookie_raw:
        for part in cookie_raw.replace("\n", " ").split(";"):
            part = part.strip()
            if part.startswith("accessCookieToken="):
                tk = part.split("=", 1)[1].strip()
                break
    if tk:
        try:
            import base64
            payload = tk.split(".")[1] + "=" * (-len(tk.split(".")[1]) % 4)
            name = json.loads(base64.urlsafe_b64decode(payload)).get("UserName") or ""
            if name:
                return name
        except Exception:
            pass
    return ""


def get_accounts():
    """返回 [(label, cookie_raw, token), ...]，label 是 JWT 里的邮箱，读不到就用“账号N”"""
    accounts = []

    def add(cookie_raw, token):
        cookie_raw = (cookie_raw or "").strip()
        token = (token or "").strip()
        if not cookie_raw and not token:
            return
        label = _account_label(cookie_raw, token) or f"账号{len(accounts) + 1}"
        accounts.append((label, cookie_raw, token))

    for part in _split_multi(cookie_env):
        add(part, "")
    for part in _split_multi(token_env):
        add("", part)
    for i in range(2, 11):
        for part in _split_multi(os.environ.get(f"IPDEEP_COOKIE_{i}", "")):
            add(part, "")
        for part in _split_multi(os.environ.get(f"IPDEEP_TOKEN_{i}", "")):
            add("", part)
    return accounts
# ====================================================


def parse_cookie_env():
    """把 IPDEEP_COOKIE 按 ; 拆成 {name: value}，跳过空项"""
    # 只提供 Token 的账号（IPDEEP_TOKEN_2 这类）：没有 Cookie，直接用 Token
    # 构造，不要回落到 cookie_env（那是 1 号账号的 Cookie，会串号）。
    if CURRENT_ACCOUNT_RAW is None and CURRENT_TOKEN:
        print("🔑 本账号只提供了 Token，没有 Cookie，用 Token 直接构造登录态")
        return {'accessCookieToken': CURRENT_TOKEN.strip()}
    raw = CURRENT_ACCOUNT_RAW if CURRENT_ACCOUNT_RAW is not None else (cookie_env or "")
    single_cookie = raw.replace('\n', ' ').strip()
    items = [c.strip() for c in single_cookie.split(';') if '=' in c]
    print(f"🔑 Cookie 共 {len(items)} 条，准备注入")
    parsed = {}
    for cookie_item in items:
        try:
            name, value = cookie_item.split('=', 1)
            parsed[name.strip()] = value.strip()
        except Exception:
            continue
    return parsed


def jwt_exp(token):
    """从 JWT 里读 exp（Unix 秒），读不到返回 None。Token 本身就是
    eyJ...eyJleHAiOjE3OTY3MDA2Mzd9...，exp=1796700637，约 2026-12-08 到期。"""
    try:
        import base64
        parts = token.split('.')
        if len(parts) < 2:
            return None
        payload = parts[1] + '=' * (-len(parts[1]) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        exp = data.get('exp')
        return int(exp) if exp else None
    except Exception:
        return None


def inject_cookies(driver, parsed):
    """用 Selenium 注入 Cookie，返回注入后浏览器里实际有的 Cookie 名列表。

    2026-12-01 第二张截图的关键信息（你自己浏览器里看到的原 Cookie 属性）：
      accessCookieToken: Domain=.ipdeep.cn, Path=/, Secure, HttpOnly,
      SameSite=Lax, Expires 约 2026-12-08, Size 374。
    Domain 是 .ipdeep.cn，不是 user.ipdeep.cn——这就是之前修错的地方：
    不写 domain 只会得到一个 host-only 的 user.ipdeep.cn Cookie，
    签到接口如果在 api.ipdeep.cn 这类其他子域上，就收不到它，
    页面能加载、按钮能点，但接口一律按未登录处理，积分 0 分、点了也没反应。
    所以这次优先按原样写 domain='ipdeep.cn'（Chrome 会存成 .ipdeep.cn），
    并带上 Secure / HttpOnly / SameSite=Lax / expiry，写不进再逐级回退。
    """
    token_exp = jwt_exp(parsed.get('accessCookieToken', '')) if 'accessCookieToken' in parsed else None
    if token_exp:
        print(f"🔑 accessCookieToken 的 JWT exp={token_exp}，将作为 Cookie 过期时间注入")
    for name, value in parsed.items():
        if name == 'g_state':
            print("⏭️ 跳过 g_state（和登录无关）")
            continue
        if not value:
            print(f"⏭️ 跳过空值 Cookie: {name}")
            continue
        candidates = []
        exp = token_exp if name == 'accessCookieToken' else None
        # 1) 完全按原 Cookie 写：父域 + Secure + HttpOnly + Lax + 过期时间
        c1 = {'name': name, 'value': value, 'domain': 'ipdeep.cn', 'path': '/',
              'secure': True, 'httpOnly': True, 'sameSite': 'Lax'}
        if exp:
            c1['expiry'] = exp
        candidates.append(c1)
        # 2) 带点的父域写法
        c2 = dict(c1); c2['domain'] = '.ipdeep.cn'; candidates.append(c2)
        # 3) 不写 domain（host-only，之前那版的做法，留作兜底）
        candidates.append({'name': name, 'value': value, 'path': '/', 'secure': True})
        candidates.append({'name': name, 'value': value, 'path': '/'})
        ok = False
        for cand in candidates:
            try:
                driver.add_cookie(cand)
                # 确认真的写进去了，并且看 domain 是什么
                got = [c for c in driver.get_cookies() if c.get('name') == name]
                if got:
                    g = got[0]
                    print(f"✅ 已注入: {name}（长度 {len(value)}，domain={g.get('domain')}，"
                          f"secure={g.get('secure')}，httpOnly={g.get('httpOnly')}，"
                          f"expiry={g.get('expiry')}）")
                    ok = True
                    break
            except Exception as e:
                print(f"⚠️ 注入 {name} 用 {cand.get('domain', '(无domain)')} 失败: {e}")
                continue
        if not ok:
            print(f"❌ {name} 四种写法都注入失败")
    try:
        injected = [c.get('name') for c in driver.get_cookies()]
        print(f"🔎 注入后浏览器里实际有的 Cookie: {injected}")
        tok = [c for c in driver.get_cookies() if c.get('name') == 'accessCookieToken']
        if tok:
            print(f"🔎 accessCookieToken 详情: {tok[0]}")
            if tok[0].get('domain') not in ('.ipdeep.cn', 'ipdeep.cn'):
                print("⚠️ 注意：Token 的 domain 不是 .ipdeep.cn，而是 "
                      f"{tok[0].get('domain')}，其他子域的接口可能收不到它。")
        elif 'accessCookieToken' in parsed:
            print("⚠️ Selenium 没写进 accessCookieToken，改用 JS 兜底注入（JS 写不出 HttpOnly/父域，仅作最后尝试）")
            try:
                driver.execute_script(
                    "document.cookie = 'accessCookieToken=' + arguments[0] + '; path=/; domain=.ipdeep.cn; Secure; SameSite=Lax';",
                    parsed['accessCookieToken'])
                print(f"🔎 JS 兜底后浏览器里实际有的 Cookie: {[c.get('name') for c in driver.get_cookies()]}")
            except Exception as e:
                print(f"⚠️ JS 兜底注入也失败: {e}")
        return [c.get('name') for c in driver.get_cookies()]
    except Exception as e:
        print(f"⚠️ 读取已注入 Cookie 失败: {e}")
        return []



def inject_auth(driver, parsed):
    """注入真正的登录态：localStorage 里的 access_token。

    从你发的 ipdeep_debug.html 对应的 JS 里确认的根因（之前全猜错了方向）：
      - 主 JS 里 Qx="access_token"，iC.getAccessToken() 读的是
        localStorage.getItem("access_token")，Kx.set 就是
        localStorage.setItem(key, JSON.stringify(value))。
      - axios 拦截器每次请求都从这里取 Token 放到
        Authorization: Bearer <token> 请求头里，Cookie 根本不参与鉴权。
      - Cookie 里的 accessCookieToken 只是登录成功后顺手用 js-cookie
        再写一份（Yx.set("accessCookieToken", token, {expires:365})），
        供跨站同步登录用，不是签到接口认的凭证。
      - 所以之前只注入 Cookie，localStorage 是空的，isLoggedIn() 为假，
        页面一直弹登录框、积分 0 分；点“立即签到”时 Vue 先检查
        CanSign（未登录时为假），直接 return，根本不会调 SignIn 接口，
        表现为“点了也没反应”。
    正确做法：把 JWT 同时写进 localStorage（按原样 JSON.stringify 包一层）
    和 Cookie，刷新后前端才能读到 Token、调 GetInfo 拿到真实积分。
    """
    token = (parsed or {}).get('accessCookieToken') or CURRENT_TOKEN or token_env or ""
    token = token.strip()
    if not token:
        print("⚠️ 没有 accessCookieToken，无法注入 localStorage 登录态")
        return False
    try:
        driver.execute_script(
            "localStorage.setItem('access_token', JSON.stringify(arguments[0]));"
            "localStorage.setItem('loginTimestamp', JSON.stringify(Date.now()));",
            token)
        got = driver.execute_script("return localStorage.getItem('access_token') || '';")
        print(f"🔑 localStorage access_token: {'已写入，长度 ' + str(len(got)) if got else '写入失败'}")
    except Exception as e:
        print(f"⚠️ 注入 localStorage 失败: {e}")
        return False
    # 2026-12-01 第二个根因：转盘页判断登录不是看 Token，而是看 userInfo。
    # JS 里 LuckyWheel 组件：_ = !!(userInfo && Object.keys(userInfo).length>0)，
    # userInfo 为空时点签到会直接弹登录框、return，根本不调接口；
    # 并且页面加载时 userInfo 为空会走 GetConfigNoSign（游客数据：0天/0分/
    # CanSign 为假），等 GetProfile 回来再重查 GetConfig——脚本 1 秒就点，
    # 点的时候拿到的还是游客数据。所以把 Cookie 里那份 userInfo 也写进
    # localStorage（Kx.get("userInfo") 读的就是 localStorage），让页面一
    # 加载就认作已登录，直接走 GetInfo。
    try:
        raw = (parsed or {}).get('userInfo') or ""
        if raw:
            decoded = driver.execute_script(
                "try { return decodeURIComponent(arguments[0]); } catch(e) { return arguments[0]; }",
                raw)
            driver.execute_script("localStorage.setItem('userInfo', arguments[0]);", decoded)
            chk = driver.execute_script("return localStorage.getItem('userInfo') || '';")
            print(f"🔑 localStorage userInfo: {'已写入，长度 ' + str(len(chk)) if chk else '写入失败'}")
    except Exception as e:
        print(f"⚠️ 注入 localStorage userInfo 失败: {e}")
    return True


def diagnose_api(driver, token):
    """用页面自己的上下文直接调一次签到接口，看服务端到底返回什么。

    不经过 Vue 的点击，只调 https://api.ipdeep.cn/api/Security/ClientLottery/
    GetActivityList -> GetInfo，打印 TotalSignDays / BalancePoints /
    TodaySigned / CanSign / SignBlockedReason / ActivityId。
    如果 CanSign 为假，这里会直接看到原因；如果 Token 被服务端拒了，
    这里会看到 401/ErrCode，而不是靠猜。
    注意：这里不带 signature 头（那是 axios 拦截器加的），如果服务端
    强制要求签名，这里会报错，那也是一种答案——说明必须走浏览器点击。
    """
    try:
        js = """
        return (async () => {
          const tk = arguments[0];
          const h = {'Authorization': 'Bearer ' + tk, 'Content-Type': 'application/json;charset=utf-8', 'lang': 'zh'};
          const out = {};
          try {
            const r1 = await fetch('https://api.ipdeep.cn/api/Security/ClientLottery/GetActivityList', {headers: h});
            out.listStatus = r1.status;
            const j1 = await r1.json();
            out.list = JSON.stringify(j1).slice(0, 600);
            const act = (j1.ResData && j1.ResData[0]) || j1.ResData || {};
            const aid = act.Id || act.ActivityId || '';
            out.activityId = aid;
            if (aid) {
              const r2 = await fetch('https://api.ipdeep.cn/api/Security/ClientLottery/GetInfo?activityId=' + encodeURIComponent(aid), {headers: h});
              out.infoStatus = r2.status;
              const j2 = await r2.json();
              const d = j2.ResData || {};
              out.info = JSON.stringify({Success: j2.Success, ErrCode: j2.ErrCode, ErrMsg: j2.ErrMsg,
                TotalSignDays: d.TotalSignDays, BalancePoints: d.BalancePoints,
                TodaySigned: d.TodaySigned, CanSign: d.CanSign,
                SignBlockedReason: d.SignBlockedReason, SignTotalDays: d.SignTotalDays,
                Status: d.Status}).slice(0, 600);
            }
            // 顺便查用户资料里微信相关的字段，看服务端到底认不认“已关注服务号”。
            // 注意：绑定微信（个人微信登录）和关注微信服务号（公众号）是两回事，
            // 服务端签到查的是后者。只打印字段名和微信相关字段的值，不打印 Token。
            try {
              const r3 = await fetch('https://api.ipdeep.cn/api/Login/GetClientUserInfo', {method: 'POST', headers: h, body: '{}'});
              const j3 = await r3.json();
              const u = j3.ResData || {};
              const wx = {};
              Object.keys(u).forEach(k => {
                if (/wechat|weixin|follow|bind/i.test(k)) wx[k] = String(u[k]).slice(0, 80);
              });
              out.profile = JSON.stringify({status: r3.status, wxKeys: wx}).slice(0, 600);
            } catch (e) { out.profileError = String(e).slice(0, 200); }
          } catch (e) { out.error = String(e).slice(0, 300); }
          return JSON.stringify(out);
        })();
        """
        res = driver.execute_script(js, token)
        print(f"🔎 接口诊断: {res}")
        return res
    except Exception as e:
        print(f"⚠️ 接口诊断失败: {e}")
        return ""


def _chrome_version_main_win():
    """Windows 上读本机 Chrome 的大版本号，让 uc 下载匹配的驱动。

    背景（2026-12-05 用户本地报错）：uc 自己判断版本失败，下载了 158 的驱动，
    但本机 Chrome 是 145，启动时报
    "This version of ChromeDriver only supports Chrome version 158 /
     Current browser version is 145.0.7632.160"。
    读注册表 HKCU/HKLM 下 Google Chrome 的 BLBeacon 项的 version 字段一般都能拿到；
    读不到返回 None，让 uc 自己判断；环境变量 CHROME_VERSION_MAIN 可强制指定。
    """
    env = os.environ.get("CHROME_VERSION_MAIN", "").strip()
    if env.isdigit():
        return int(env)
    try:
        import winreg
        for root, sub in (
            (winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Google\Chrome\BLBeacon"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Google\Chrome\BLBeacon"),
        ):
            try:
                with winreg.OpenKey(root, sub) as key:
                    version, _ = winreg.QueryValueEx(key, "version")
                    major = int(str(version).split(".")[0])
                    print(f"🔍 本机 Chrome 大版本: {major}")
                    return major
            except OSError:
                continue
    except Exception as e:
        print(f"⚠️ 读取本机 Chrome 版本失败（将由 uc 自动判断）: {e}")
    return None


def setup_driver_and_cookies():
    """
    初始化无头浏览器并注入 Cookie
    （照搬 NodeSeek 脚本的思路：先打开同域页面定住域名，
    再 add_cookie，最后刷新让登录态生效）
    """
    try:
        if not cookie_env and not localstorage_env and not CURRENT_ACCOUNT_RAW and not CURRENT_TOKEN:
            msg = "❌ 未找到 IPDEEP_COOKIE 环境变量配置"
            print(msg)
            send_notification("配置错误", msg)
            return None

        print("🌐 开始初始化浏览器...")
        options = uc.ChromeOptions()
        options.add_argument('--no-sandbox')
        options.add_argument('--disable-dev-shm-usage')

        if headless:
            print("👁️ 启用无头模式...")
            options.add_argument('--headless')
            options.add_argument('--disable-blink-features=AutomationControlled')
            options.add_argument('--disable-gpu')
            options.add_argument('--window-size=1920,1080')
            options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')

        print("🚀 正在启动 Chrome...")
        # Windows 本地测试（VSCode 里跑）：不写死 /usr/bin/chromedriver 和
        # chromium-browser，那两个路径只在青龙容器里才有。Windows 上让
        # undetected_chromedriver 自动找本机 Chrome 并下载匹配的驱动。
        # 青龙容器里还是走原来的两个路径，行为不变。
        import sys
        if sys.platform.startswith('win'):
            # Windows 上 undetected_chromedriver 的老毛病：我们手动 driver.quit()
            # 之后，解释器退出时 Chrome.__del__ 又会再调一次 quit()，句柄已失效，
            # 报 OSError: [WinError 6] 句柄无效（无害，但刷屏）。既然下面手动 quit，
            # 直接把析构换成空操作，退出时不再重复清理。
            uc.Chrome.__del__ = lambda self: None
            # 按本机 Chrome 大版本下载驱动，不让 uc 自己猜（它猜错过：下了 158 的
            # 驱动，本机 Chrome 却是 145，启动直接失败）。升级 Chrome 到最新版后，
            # 这里读到的就是新版本，驱动也会跟着换，不用改代码。
            driver = uc.Chrome(options=options,
                               version_main=_chrome_version_main_win())
        else:
            # 青龙容器里一般有 /usr/bin/chromedriver 和 chromium-browser；但容器
            # 重建/更新后手动装的东西会丢（2026-12-05 09:40 那次就是驱动没了，
            # uc 的 patcher 在 open('/usr/bin/chromedriver') 那步直接报
            # FileNotFoundError，整个任务起不来）。先检查路径在不在，不在就改走
            # uc 自动下载驱动，和 Windows 一样；如果连 chromium-browser 也没了，
            # 自动下载也起不来，就得在容器里重装 chromium（见下面的报错提示）。
            import os
            if os.path.exists('/usr/bin/chromedriver') and os.path.exists('/usr/bin/chromium-browser'):
                driver = uc.Chrome(
                    options=options,
                    driver_executable_path='/usr/bin/chromedriver',
                    browser_executable_path='/usr/bin/chromium-browser'
                )
            else:
                print("⚠️ /usr/bin/chromedriver 或 chromium-browser 不存在，改用 uc 自动下载驱动")
                driver = uc.Chrome(options=options)

        if headless:
            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            driver.set_window_size(1920, 1080)

        print("✅ Chrome 启动成功！")

        # 先打开目标站，定住 user.ipdeep.cn 这个域，才能 add_cookie
        driver.get('https://user.ipdeep.cn/lucky-wheel')
        time.sleep(3)

        parsed_cookies = parse_cookie_env()
        if parsed_cookies:
            print("🔑 正在注入 Cookie...")
            inject_cookies(driver, parsed_cookies)
            inject_auth(driver, parsed_cookies)

        if localstorage_env:
            print("🔑 正在注入 localStorage...")
            try:
                data = json.loads(localstorage_env)
                for k, v in data.items():
                    if not isinstance(v, str):
                        v = json.dumps(v, ensure_ascii=False)
                    driver.execute_script(
                        "localStorage.setItem(arguments[0], arguments[1]);",
                        k, v
                    )
                print(f"✅ 已注入 {len(data)} 个 localStorage 项")
            except Exception as e:
                print(f"⚠️ localStorage 注入失败: {str(e)}")

        print("🔄 刷新页面使登录态生效...")
        driver.get('https://user.ipdeep.cn/lucky-wheel')
        time.sleep(4)

        try:
            after = [c.get('name') for c in driver.get_cookies()]
            print(f"🔎 刷新后浏览器里实际有的 Cookie: {after}")
        except Exception:
            after = []
        # 关键修复：刷新后 accessCookieToken 经常会消失（实测就是这样丢的），
        # 丢了就地补注一次，补注后不再刷新，直接用这个页面去点签到。
        if 'accessCookieToken' not in after and parsed_cookies.get('accessCookieToken'):
            print("⚠️ 刷新后 accessCookieToken 消失了，就地补注一次（不再刷新）")
            inject_cookies(driver, parsed_cookies)
            inject_auth(driver, parsed_cookies)
            time.sleep(2)
            try:
                after = [c.get('name') for c in driver.get_cookies()]
                print(f"🔎 补注后浏览器里实际有的 Cookie: {after}")
            except Exception:
                pass
        # 注意：“我的总积分”即使未登录也会在页面里显示 0 分，不能只凭它判断登录。
        # 真正的判断是：刷新/补注后 accessCookieToken 还在不在。
        page_source = driver.page_source
        if 'accessCookieToken' not in after:
            print("❌ accessCookieToken 在刷新后丢了且补注失败，点签到大概率没反应。")
            print("   请检查：1) 青龙环境变量 IPDEEP_COOKIE 是否完整；2) 这个 Token 在你自己浏览器里")
            print("   Application -> Cookies 里看一下 Domain / Path / Expires 是什么，发给我。")
            try:
                driver.save_screenshot('ipdeep_login_failed.png')
            except Exception:
                pass
        elif '我的总积分' not in page_source:
            print("⚠️ Token 还在，但页面里没找到“我的总积分”，页面可能没加载完。")
        else:
            print("✅ Token 还在，签到面板已加载")

        return driver

    except Exception as e:
        print(f"💥 设置浏览器和 Cookie 时出错: {str(e)}")
        traceback.print_exc()
        send_notification("环境异常", f"环境初始化出错: {str(e)}")
        return None


def extract_points(driver):
    """从页面提取总积分，失败也不影响签到主流程"""
    global TASK_STATUS
    try:
        text = driver.execute_script("return document.body.innerText;")
        m = re.search(r"我的总积分\s*(\d+)", text)
        if m:
            # 2026-12-05 教训：这里原来返回的是字符串 "70"，do_draws 里
            # points - DRAW_KEEP_POINTS 会报 TypeError，直接把整个脚本崩掉，
            # 抽奖没抽成、通知也没发。必须转 int 再返回。
            TASK_STATUS["points"] = int(m.group(1))
            print(f"💰 当前总积分: {m.group(1)} 分")
            return int(m.group(1))
        # 备用：页面源码里找
        m2 = re.search(r"我的总积分[^0-9]{0,20}(\d+)", driver.page_source)
        if m2:
            TASK_STATUS["points"] = int(m2.group(1))
            print(f"💰 当前总积分(备用正则): {m2.group(1)} 分")
            return int(m2.group(1))
    except Exception as e:
        print(f"⚠️ 提取积分失败 (不影响签到): {str(e)}")
    return None


def _body_text(driver):
    try:
        return driver.execute_script("return document.body.innerText;") or ""
    except Exception:
        return ""


def extract_days(driver):
    """返回 int 累计签到天数，失败返回 None"""
    try:
        text = _body_text(driver)
        m = re.search(r"累计签到天数\s*(\d+)", text)
        if m:
            TASK_STATUS["checkin_days"] = int(m.group(1))
            print(f"📅 累计签到天数: {m.group(1)} 天")
            return int(m.group(1))
    except Exception as e:
        print(f"⚠️ 提取签到天数失败: {e}")
    return None


# ---- 2026-12-01 修复：按钮定位方式 ----
# 之前失败的根因：用的是 XPath //button[contains(text(), '立即签到')]
# 但 IPDeep 这个按钮是 Vue / Ant Design 结构，文字在子 <span> 里：
#   <button><span>立即签到</span></button>
# button 本身的直接 text() 是空的，所以 contains(text(), ...) 永远匹配不到，
# 等 20 秒超时就报“没等到签到按钮”，其实页面已登录、按钮就在眼前。
# 改成用 JS 按 innerText 找 button，innerText 会包含子 span 的文字，就能找到了。
FIND_SIGN_JS = """
() => {
  const btns = Array.from(document.querySelectorAll('button'));
  const toSign = btns.find(b => (b.innerText || '').includes('立即签到'));
  if (toSign) return {state: 'to_sign', disabled: !!toSign.disabled, text: toSign.innerText.trim()};
  const signed = btns.find(b => (b.innerText || '').includes('已签到'));
  if (signed) return {state: 'signed', disabled: !!signed.disabled, text: signed.innerText.trim()};
  // 兜底：文字不在 button 里，在别的叶子元素里
  const leaf = Array.from(document.querySelectorAll('*')).find(
    e => e.children.length === 0 && (e.innerText || '').trim() === '立即签到'
  );
  if (leaf) return {state: 'to_sign_fallback', text: '立即签到'};
  return {state: 'none', buttons: btns.map(b => (b.innerText || '').trim()).filter(Boolean).slice(0, 20)};
}
"""

CLICK_SIGN_JS = """
() => {
  const btns = Array.from(document.querySelectorAll('button'));
  let b = btns.find(x => (x.innerText || '').includes('立即签到'));
  if (!b) {
    const leaf = Array.from(document.querySelectorAll('*')).find(
      e => e.children.length === 0 && (e.innerText || '').trim() === '立即签到'
    );
    if (leaf) b = leaf.closest('button') || leaf;
  }
  if (!b) return 'not_found';
  // 把元素本身返回给 Python，让 Python 先用 Selenium 原生 click() 点一次，
  // 原生点击会走真实的鼠标事件链，Vue 的 @click 更容易响应；
  // 如果原生点不了，再回退到 JS click + 派发 pointer/mouse 事件。
  window.__signBtn = b;
  return 'found';
}
"""


def dump_debug(driver, reason):
    """失败时把页面上所有按钮文字、截图、源码都留下来，方便下次定位"""
    try:
        state = driver.execute_script(f"return ({FIND_SIGN_JS})();")
        print(f"🔎 调试信息 [{reason}]：{state}")
    except Exception as e:
        print(f"🔎 调试信息获取失败: {e}")
    try:
        driver.save_screenshot('ipdeep_sign_exception.png')
        print("📸 已保存截图 ipdeep_sign_exception.png")
    except Exception:
        pass
    try:
        with open('ipdeep_debug.html', 'w', encoding='utf-8') as f:
            f.write(driver.page_source)
        print("📄 已保存页面源码 ipdeep_debug.html")
    except Exception as e:
        print(f"⚠️ 保存源码失败: {e}")


def click_sign_button(driver):
    """
    核心签到：只模拟点击“立即签到”按钮，不碰抽奖。
    对应 NodeSeek 脚本里的 click_sign_icon()。
    """
    global TASK_STATUS
    try:
        print("🔍 开始检查签到状态...")
        driver.get('https://user.ipdeep.cn/lucky-wheel')
        time.sleep(3)
        # 每次 driver.get() 都可能把 accessCookieToken 清掉，所以这里再补注一次，
        # 补注后不再刷新，直接在这个页面上找按钮、点按钮。
        if cookie_env:
            try:
                _parsed = parse_cookie_env()
                _names = inject_cookies(driver, _parsed)
                inject_auth(driver, _parsed)
                print(f"🔎 点签到前浏览器里实际有的 Cookie: {_names}")
                if 'accessCookieToken' not in _names:
                    print("❌ 点签到前 accessCookieToken 还是不在，点下去大概率没反应，先停下来报异常")
                    dump_debug(driver, "点签到前 Token 丢失")
                    TASK_STATUS["sign"] = "签到异常"
                    return False
            except Exception as e:
                print(f"⚠️ 点签到前补注 Cookie 失败: {e}")

        # 关键：这个页面刚加载时会先闪一下“今日还未签到”，
        # 数据回来后才会变成“已签到”，所以必须等按钮真正出现再判断，
        # 不能一进页面就按 page_source 下结论。
        # 更关键的是：刚加载时拿到的可能是游客数据（GetInfoNoSign：0天/0分/
        # CanSign 为假），这时点签到 Vue 会直接 return。所以先等几秒，
        # 等 GetProfile + GetInfo 回来，再做一次接口诊断，看服务端真实状态。
        try:
            _tok = (parse_cookie_env().get('accessCookieToken') or CURRENT_TOKEN or token_env or "").strip()
            if _tok:
                time.sleep(8)
                diagnose_api(driver, _tok)
        except Exception as e:
            print(f"⚠️ 诊断前等待失败: {e}")
        # 用 JS 轮询 30 秒，每秒查一次按钮状态。
        state = {'state': 'none'}
        for i in range(30):
            try:
                state = driver.execute_script(f"return ({FIND_SIGN_JS})();")
            except Exception as e:
                print(f"⚠️ 第 {i+1} 秒查找按钮出错: {e}")
                state = {'state': 'none'}
            if state.get('state') in ('to_sign', 'signed', 'to_sign_fallback'):
                print(f"✅ 第 {i+1} 秒找到签到按钮：{state}")
                break
            if i % 5 == 0:
                print(f"⏳ 等待签到按钮出现... ({i+1}/30 秒)")
            time.sleep(1)
        else:
            print("⚠️ 30 秒内没等到签到按钮，可能是页面没加载出来或登录已失效")
            dump_debug(driver, "等待按钮超时")
            TASK_STATUS["sign"] = "签到异常"
            return False

        time.sleep(2)
        points_before = extract_points(driver)

        if state.get('state') == 'signed':
            print("🎉 提示：今天已签到，请勿重复签到！")
            TASK_STATUS["sign"] = "今日已签"
            return True

        # 到这里就是 to_sign / to_sign_fallback，可以点了
        # 先用 Selenium 原生 click()（真实鼠标事件链，Vue @click 更容易响应），
        # 失败再回退到 JS click + 派发 pointer/mouse 事件。
        # 之前只用 JS element.click()，点了也没反应，疑似 Vue 没收到事件。
        print("🎯 准备点击 [立即签到]")
        clicked = False
        try:
            found = driver.execute_script(f"return ({CLICK_SIGN_JS})();")
            print(f"🖱️ 找到按钮: {found}")
            if found == 'not_found':
                print("⚠️ 点击时按钮又找不到了")
                dump_debug(driver, "点击时按钮丢失")
                TASK_STATUS["sign"] = "签到失败"
                return False
            btn = driver.execute_script("return window.__signBtn;")
            if btn is not None:
                try:
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                    time.sleep(1)
                    btn.click()
                    clicked = True
                    print("🏆 原生 click() 已点击 [立即签到]！")
                except Exception as e:
                    print(f"⚠️ 原生 click() 失败 ({e})，回退到 JS 点击")
            if not clicked:
                driver.execute_script(
                    "const b = window.__signBtn; if (b) {"
                    " b.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));"
                    " b.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));"
                    " b.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));"
                    " b.dispatchEvent(new MouseEvent('click', {bubbles: true})); b.click(); }")
                clicked = True
                print("🏆 JS 点击 + 事件派发已执行 [立即签到]！")
        except Exception as click_error:
            print(f"⚠️ 点击签到按钮失败: {str(click_error)}")
            dump_debug(driver, "点击异常")
            TASK_STATUS["sign"] = "签到失败"
            return False

        # 点完等接口返回，轮询确认状态
        # 同时抓页面上的提示气泡（el-message）：服务端报错（比如
        # “请关注微信服务号后再进行签到”）是走气泡显示的，页面状态不会变，
        # 不抓气泡就只能看到“还是未签到”，不知道真正原因。
        for i in range(10):
            time.sleep(1)
            try:
                toasts = driver.execute_script(
                    "return Array.from(document.querySelectorAll('.el-message__content, .el-message'))"
                    ".map(e => (e.innerText || '').trim()).filter(Boolean);")
                if toasts:
                    print(f"💬 点完页面提示：{' | '.join(toasts)}")
                    if any('关注' in t and '微信' in t for t in toasts):
                        print("⚠️ 签到被服务端拦住了：需要先关注 IPDeep 微信服务号，"
                              "再跑这个脚本。关注方法见脚本顶部说明。")
                        TASK_STATUS["sign"] = "签到失败（需关注微信服务号）"
                        dump_debug(driver, "点完提示需关注微信服务号")
                        return False
            except Exception:
                pass
            try:
                state = driver.execute_script(f"return ({FIND_SIGN_JS})();")
            except Exception:
                continue
            if state.get('state') == 'signed':
                print("✅ 签到成功，已变成“已签到”状态")
                extract_points(driver)
                TASK_STATUS["sign"] = "签到成功"
                return True

        extract_points(driver)
        page_source = driver.page_source
        _body = ""
        try:
            _body = driver.execute_script("return document.body.innerText;") or ""
        except Exception:
            pass
        if any(k in _body for k in ['请先登录', '请登录', '登录已过期', 'Token 已过期', '未登录']):
            print("⚠️ 点完弹出了登录提示，说明 Token 已被服务端拒绝/清除，不是按钮没点上")
            dump_debug(driver, "点完弹出登录提示")
            TASK_STATUS["sign"] = "签到失败"
            return False
        if '今日已签到' in page_source:
            print("✅ 签到成功，已变成“今日已签到”")
            TASK_STATUS["sign"] = "签到成功"
        elif '今日还未签到' in page_source:
            print("⚠️ 点完还是“今日还未签到”，可能没点上或接口报错，请看截图/源码")
            try:
                _t = _body.replace('\n', ' | ')[:500]
                print(f"🔎 点完页面正文（前500字）: {_t}")
            except Exception:
                pass
            dump_debug(driver, "点完仍未签到")
            TASK_STATUS["sign"] = "签到失败"
        else:
            # 页面文案没变但也没报错，先按成功记，靠积分变化二次确认
            print(f"ℹ️ 点完页面文案没明确变化，签到前积分 {points_before}，当前 {TASK_STATUS['points']}，请以总积分是否 +10 为准")
            TASK_STATUS["sign"] = "签到成功(待确认)"

        return True

    except Exception as e:
        print(f"💥 签到过程中出错: {str(e)}")
        dump_debug(driver, "签到异常")
        traceback.print_exc()
        TASK_STATUS["sign"] = "签到异常"
        return False



# 抽奖按钮：转盘下方蓝色按钮，文案是“开始抽奖 20积分/次”，同样用 innerText 找。
# 注意：抽奖按钮的 DOM 还没在真实运行里验证过，如果找不到按钮，do_draws 会
# 打印按钮列表并跳过，不会把签到结果也搞坏。
FIND_DRAW_JS = """
() => {
  const btns = Array.from(document.querySelectorAll('button'));
  const b = btns.find(x => (x.innerText || '').includes('开始抽奖'));
  if (b) return {state: 'found', disabled: !!b.disabled, text: b.innerText.trim()};
  return {state: 'none', buttons: btns.map(x => (x.innerText || '').trim()).filter(Boolean).slice(0, 30)};
}
"""

CLICK_DRAW_JS = """
() => {
  const btns = Array.from(document.querySelectorAll('button'));
  const b = btns.find(x => (x.innerText || '').includes('开始抽奖'));
  if (!b) return 'not_found';
  if (b.disabled) return 'disabled';
  window.__drawBtn = b;
  return 'found';
}
"""

CLOSE_MODAL_JS = """
() => {
  // 关中奖结果弹窗（Element Plus 的 el-overlay-message-box）。
  // 2026-12-05 教训：第 1 次抽完只按了 ESC（esc_sent），弹窗的遮罩其实还在，
  // 第 2/3 次原生 click() 被它挡住报 element click intercepted，虽然回退 JS
  // 点击成功了，但日志里全是报错。所以关弹窗要按这个顺序多试几种：
  // 知道了/确定类按钮（包含匹配，不只全等）-> 右上角 X -> 点遮罩 -> ESC。
  // 注意：不点“再抽一次”，那是下一轮的入口，由循环控制。
  const btns = Array.from(document.querySelectorAll(
    '.el-overlay-message-box button, .el-message-box button, .el-dialog button, button'));
  const closeBtn = btns.find(x => {
    const t = (x.innerText || '').trim();
    return t === '知道了' || t === '确定' || t === '关闭' || t === '领取' ||
           t.includes('知道了') || t === '确认';
  });
  if (closeBtn) { closeBtn.click(); return 'clicked_' + (closeBtn.innerText || '').trim(); }
  const x = document.querySelector('.el-message-box__headerbtn, .el-dialog__headerbtn, .ant-modal-close, [aria-label="Close"]');
  if (x) { x.click(); return 'clicked_x'; }
  const mask = document.querySelector('.el-overlay-message-box, .el-overlay');
  if (mask) { mask.dispatchEvent(new MouseEvent('click', {bubbles: true})); }
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
  return 'esc_sent';
}
"""

# 结果弹窗是不是还盖在页面上（可见才算，隐藏的不算）
CHECK_DIALOG_JS = """
() => {
  const d = document.querySelector('.el-overlay-message-box, .el-message-box, [role="dialog"]');
  if (!d) return false;
  const r = d.getBoundingClientRect();
  const cs = getComputedStyle(d);
  return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden';
}
"""


def extract_prize_text(driver, wait_sec=5):
    """从弹窗/页面里提取本次中奖文案，找不到就返回 None。
    2026-12-05 教训：第 1 次的奖品被记成“中奖记录”——那只是页面上的一个
    栏目名，正则 `中奖...` 把它当奖品抓了；而且转盘转完弹窗有个动画，
    文案可能晚 1-2 秒才出现。所以改成轮询几秒等“恭喜获得”出现，
    “中奖”后面必须跟奖品关键词（代金券/流量/GB）才算， bare 的“中奖记录”不要。
    """
    for _ in range(wait_sec):
        try:
            text = _body_text(driver)
            for pat in [r"恭喜获得[^\n]{0,50}",
                        r"恭喜[^\n]{0,40}(?:代金券|流量|GB)",
                        r"获得[^\n]{0,40}(?:代金券|流量|GB)",
                        r"中奖[^\n]{0,40}(?:代金券|流量|GB)"]:
                m = re.search(pat, text)
                if m:
                    return m.group(0).strip()
            for kw in ["3 美元代金券", "2 美元代金券", "1 美元代金券", "2GB", "1GB"]:
                if kw in text:
                    return kw
        except Exception as e:
            print(f"⚠️ 提取中奖文案失败: {e}")
            return None
        time.sleep(1)
    return None


def close_result_dialog(driver):
    """关中奖结果弹窗，并确认它真的消失了；关不掉就再试一次。
    2026-12-05 教训：只按一次 ESC 没关掉，遮罩还盖着，下一次原生 click()
    被挡住报 element click intercepted。所以关完要检查，还在就再关一次。
    """
    for attempt in (1, 2):
        try:
            res = driver.execute_script(f"return ({CLOSE_MODAL_JS})();")
            print(f"   关闭弹窗（第{attempt}次）: {res}")
        except Exception as e:
            print(f"   关闭弹窗失败: {e}")
            return
        time.sleep(1.5)
        try:
            still = driver.execute_script(f"return ({CHECK_DIALOG_JS})();")
        except Exception:
            still = False
        if not still:
            return
        print("   ⚠️ 弹窗还在，再关一次")
    print("   ⚠️ 弹窗两次都没关掉，继续下一次（原生点击可能被挡住，会自动回退 JS 点击）")


def do_draws(driver):
    """每满 DRAW_EVERY_DAYS（默认 10 天）消耗积分抽奖。不到抽奖日 / 积分不够时直接跳过，不报错。"""
    if not DRAW_ENABLED:
        print("⏭️ 抽奖已关闭（IPDEEP_DRAW_ENABLED=false），只签到不抽奖")
        TASK_STATUS["draw"] = "已关闭"
        return

    days = extract_days(driver)
    points = extract_points(driver)
    # 双保险：万一哪天页面文案变了导致 extract_points 返回了奇怪的东西，
    # 这里转不成 int 就直接跳过抽奖，别让一次类型错误崩掉整个任务。
    try:
        points = int(points) if points is not None else None
        days = int(days) if days is not None else None
    except (TypeError, ValueError):
        print(f"⚠️ 积分/天数不是数字（days={days!r}，points={points!r}），本次跳过抽奖")
        TASK_STATUS["draw"] = "跳过（数据异常）"
        return
    if days is None:
        print("⚠️ 读不到累计签到天数，本次跳过抽奖（只签到）")
        TASK_STATUS["draw"] = "跳过（天数未知）"
        return
    if points is None:
        print("⚠️ 读不到总积分，本次跳过抽奖（只签到）")
        TASK_STATUS["draw"] = "跳过（积分未知）"
        return

    # 2026-12-05 改：抽奖改成每 10 天一次（第 10/20/30 天），不是每天都抽。
    # 不到抽奖日只签到，积分继续攒着，到抽奖日一次抽完。
    # 注意：如果某天签到失败导致正好跳过了 10 的倍数那天（比如从 9 天直接到 11 天），
    # 那次抽奖就顺延到下一个倍数日（20 天），积分不会丢，只是晚几天抽。
    if DRAW_EVERY_DAYS > 1 and days % DRAW_EVERY_DAYS != 0:
        next_draw_day = ((days // DRAW_EVERY_DAYS) + 1) * DRAW_EVERY_DAYS
        print(f"⏭️ 累计签到 {days} 天，本次不是抽奖日（每 {DRAW_EVERY_DAYS} 天抽一次，"
              f"下次抽奖是第 {next_draw_day} 天，当前 {points} 分）")
        TASK_STATUS["draw"] = f"非抽奖日，下次第{next_draw_day}天"
        return

    available = points - DRAW_KEEP_POINTS
    if available < 20:
        print(f"⏭️ 已满 {days} 天，但积分只有 {points} 分（要留 {DRAW_KEEP_POINTS} 分），不够抽 1 次（20 分/次），跳过抽奖")
        TASK_STATUS["draw"] = "积分不够，跳过"
        return

    max_draws = min(available // 20, DRAW_MAX_PER_RUN)
    print(f"🎡 已满 {days} 天，总积分 {points} 分，本次最多抽 {max_draws} 次（20 分/次，保留 {DRAW_KEEP_POINTS} 分）")

    count = 0
    for n in range(1, max_draws + 1):
        points_now = extract_points(driver)
        if points_now is None or points_now - DRAW_KEEP_POINTS < 20:
            print(f"⏹️ 第 {n} 次前积分只剩 {points_now} 分，不够再抽，停止")
            break
        try:
            state = driver.execute_script(f"return ({FIND_DRAW_JS})();")
            print(f"🔍 第 {n} 次抽奖，按钮状态：{state}")
            if state.get('state') != 'found':
                print("⚠️ 找不到“开始抽奖”按钮，停止抽奖（已抽部分有效）")
                dump_debug(driver, f"第{n}次找不到抽奖按钮")
                break
            if state.get('disabled'):
                print("⚠️ “开始抽奖”按钮不可点（可能是积分不够），停止抽奖")
                break
            found = driver.execute_script(f"return ({CLICK_DRAW_JS})();")
            if found != 'found':
                print(f"⚠️ 第 {n} 次点击失败: {found}，停止抽奖")
                break
            btn = driver.execute_script("return window.__drawBtn;")
            if btn is not None:
                try:
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                    time.sleep(1)
                    btn.click()
                    print(f"🏆 第 {n} 次原生 click() 已点击 [开始抽奖]！")
                except Exception as e:
                    print(f"⚠️ 第 {n} 次原生 click() 失败 ({e})，回退到 JS 点击")
                    driver.execute_script("window.__drawBtn.click();")
            else:
                driver.execute_script(
                    "const b = window.__drawBtn; if (b) {"
                    " b.dispatchEvent(new MouseEvent('click', {bubbles: true})); b.click(); }")
        except Exception as e:
            print(f"⚠️ 第 {n} 次抽奖点击异常: {e}")
            break

        # 转盘转 + 弹窗出现，等 6 秒再读结果
        time.sleep(6)
        prize = extract_prize_text(driver)
        if prize:
            print(f"🎁 第 {n} 次中奖：{prize}")
            TASK_STATUS["prizes"].append(prize)
        else:
            print(f"ℹ️ 第 {n} 次没读到中奖文案（可能弹窗还没出 / 文案格式变了），看截图确认")
            try:
                driver.save_screenshot(f'ipdeep_draw_{n}.png')
            except Exception:
                pass
        count += 1

        # 关掉中奖弹窗（确认真的关掉了再抽下一次），关不掉也等几秒继续，别卡死
        close_result_dialog(driver)
        # 2026-12-05：3 次中奖记录只隔 13-14 秒，太规律、太像机器。
        # 间隔从 5 秒加到 15 秒，实际每次再随机多等 0-5 秒，间隔不固定。
        _gap = DRAW_INTERVAL_SEC + random.uniform(0, 5)
        print(f"⏳ 间隔 {_gap:.1f} 秒后抽下一次...")
        time.sleep(_gap)

    TASK_STATUS["draw_count"] = count
    extract_points(driver)
    if count > 0:
        TASK_STATUS["draw"] = f"已抽 {count} 次"
        print(f"✅ 本次共抽奖 {count} 次，剩余积分 {TASK_STATUS['points']} 分")
    else:
        TASK_STATUS["draw"] = "本次 0 次"
        print("ℹ️ 本次没有成功抽奖")


if __name__ == "__main__":
    print("---------- IPDeep 签到+抽奖任务开始 ----------")
    print(f"抽奖配置：开启={DRAW_ENABLED}，"
          f"每 {DRAW_EVERY_DAYS} 天抽一次（第 10/20/30 天），"
          f"单次最多 {DRAW_MAX_PER_RUN} 次，保留 {DRAW_KEEP_POINTS} 分，"
          f"抽奖间隔 {DRAW_INTERVAL_SEC} 秒（+随机 0-5 秒）")
    accounts = get_accounts()
    if not accounts:
        print("❌ 没找到任何账号：请在青龙里设 IPDEEP_COOKIE（账号1），"
              "多账号再加 IPDEEP_COOKIE_2、IPDEEP_COOKIE_3……（或 IPDEEP_TOKEN_2……）")
        send_notification("配置错误", "没找到任何账号，请设置 IPDEEP_COOKIE")
    summaries = []
    for idx, (label, craw, tok) in enumerate(accounts, 1):
        CURRENT_ACCOUNT_RAW = craw or None
        CURRENT_TOKEN = tok
        IPDEEP_USER = label
        TASK_STATUS["sign"] = "未执行"
        TASK_STATUS["points"] = "未知"
        TASK_STATUS["checkin_days"] = "未知"
        TASK_STATUS["draw"] = "未执行"
        TASK_STATUS["draw_count"] = 0
        TASK_STATUS["prizes"] = []
        # Cookie 过期预检：Token 的过期时间就写在 JWT 自己的 exp 里，
        # 不用等浏览器跑完才发现。过期了直接跳过，不开浏览器，
        # 汇总里写明“Cookie 已过期”，通知标题会变成“任务出现异常”。
        _tok = ""
        try:
            _parsed = parse_cookie_env()
            _tok = (_parsed.get('accessCookieToken') or CURRENT_TOKEN or "").strip()
        except Exception:
            _tok = (CURRENT_TOKEN or "").strip()
        _exp = jwt_exp(_tok) if _tok else None
        _expired = False
        if _exp:
            import datetime as _dt
            _now = int(time.time())
            _exp_str = _dt.datetime.fromtimestamp(_exp).strftime('%Y-%m-%d %H:%M')
            if _exp <= _now:
                _past = _now - _exp
                _past_str = f"{_past // 86400} 天" if _past >= 86400 else f"{_past // 3600} 小时"
                print(f"❌ 账号 {label} 的 Token 已过期（到期 {_exp_str}，已过期 {_past_str}），"
                      "跳过浏览器，请重新复制 Cookie 到青龙环境变量")
                TASK_STATUS["sign"] = "Cookie 已过期"
                summaries.append(f"{label}：签到 Cookie 已过期（Token 到期 {_exp_str}，已过期 {_past_str}），请重新复制 Cookie")
                _expired = True
            elif _exp - _now < 24 * 3600:
                _left = (_exp - _now) // 3600
                print(f"⚠️ 账号 {label} 的 Token 将在 {_left} 小时后过期（到期 {_exp_str}），记得及时更新 Cookie")
        if _expired:
            if idx < len(accounts):
                print(f"⏳ 间隔 {ACCOUNT_INTERVAL_SEC} 秒后跑下一个账号...")
                time.sleep(ACCOUNT_INTERVAL_SEC)
            continue
        print(f"\n========== 账号 {idx}/{len(accounts)}：{label} ==========")
        driver = setup_driver_and_cookies()
        if driver:
            # 1. 每天先签到
            click_sign_button(driver)
            # 2. 累计天数满设置的天数后，再消耗积分抽奖（不到天数/积分不够会自动跳过）
            # 抽奖环节单独保护：抽奖出任何错都只记“抽奖异常”，不能像 2026-12-05
            # 那次一样把整个脚本崩掉、导致汇总通知也发不出去。
            try:
                do_draws(driver)
            except Exception as e:
                print(f"⚠️ 抽奖环节出错（签到不受影响）: {e}")
                traceback.print_exc()
                TASK_STATUS["draw"] = "抽奖异常"
            print("👋 正在关闭浏览器，释放系统内存...")
            try:
                driver.quit()
            except Exception as e:
                print(f"⚠️ 关闭浏览器时出错（不影响签到/抽奖结果）: {e}")
        else:
            print(f"❌ 账号 {label} 浏览器初始化失败")
            TASK_STATUS["sign"] = "签到异常"
        prizes_text = "、".join(TASK_STATUS["prizes"]) if TASK_STATUS["prizes"] else "无"
        summaries.append(
            f"{label}：签到 {TASK_STATUS['sign']}，累计 {TASK_STATUS['checkin_days']} 天，"
            f"总积分 {TASK_STATUS['points']} 分，抽奖 {TASK_STATUS['draw']}，奖品 {prizes_text}")
        if idx < len(accounts):
            print(f"⏳ 间隔 {ACCOUNT_INTERVAL_SEC} 秒后跑下一个账号...")
            time.sleep(ACCOUNT_INTERVAL_SEC)
    # 汇总通知的标题别用最后一个账号的名字：单账号显示该账号邮箱，
    # 多账号显示“2个账号”这种，避免看着像只跑了一个号。
    IPDEEP_USER = accounts[0][0] if len(accounts) == 1 else f"{len(accounts)}个账号"
    summary_msg = "🏅 签到+抽奖汇总\n" + "\n".join(summaries)
    print(summary_msg)
    if summaries and all(("成功" in s or "今日已签" in s) for s in summaries):
        send_notification("任务完成", summary_msg)
    else:
        send_notification("任务出现异常", summary_msg)
    print("---------- IPDeep 签到+抽奖任务结束 ----------")
