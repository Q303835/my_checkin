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
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# 全局变量，用来存储抓取到的用户名
V2EX_USER = "未知用户"

# ==================== 青龙通知模块引入 ====================
def send_notification(title, content):
    """
    调用青龙面板自带的通知系统
    """
    global V2EX_USER
    full_title = f"V2EX - [{V2EX_USER}] - {title}"
    print(f"📣 尝试发送通知: [{full_title}] {content}")
    try:
        from notify import send
        send(full_title, content)
        print("✅ 青龙通知发送成功！")
    except ImportError:
        print("⚠️ 未找到青龙 notify.py 模块，如果你在本地运行此脚本，该提示可忽略。")
    except Exception as e:
        print(f"❌ 发送通知时发生异常: {str(e)}")
# ========================================================

# 从环境变量中读取 Cookie
cookie_env = os.environ.get("V2EX_COOKIE") or os.environ.get("cookie")
# 是否使用无头模式，青龙面板中务必保持为 True
headless = os.environ.get("HEADLESS", "true").lower() == "true"

def setup_driver_and_cookies():
    """
    初始化无头浏览器并注入 V2EX Cookie
    """
    try:
        if not cookie_env:
            msg = "❌ 未找到 V2EX_COOKIE 环境变量配置"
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
        driver = uc.Chrome(
            options=options,
            driver_executable_path='/usr/bin/chromedriver',
            browser_executable_path='/usr/bin/chromium-browser'
        )
        
        if headless:
            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            driver.set_window_size(1920, 1080)
        
        print("✅ Chrome 启动成功！")
        print("🔑 正在注入 Cookie...")
        
        driver.get('https://www.v2ex.com/robots.txt')
        time.sleep(3)
        
        single_cookie = cookie_env.split('\n')[0].strip()
        
        for cookie_item in single_cookie.split(';'):
            if '=' in cookie_item:
                try:
                    name, value = cookie_item.strip().split('=', 1)
                    driver.add_cookie({
                        'name': name, 
                        'value': value, 
                        'domain': '.v2ex.com',
                        'path': '/'
                    })
                except Exception as e:
                    print(f"⚠️ 设置单条 cookie 出错: {str(e)}")
                    continue
        
        print("🔄 刷新页面使登录态生效...")
        driver.get('https://www.v2ex.com/')
        time.sleep(4) 
        
        return driver
        
    except Exception as e:
        print(f"💥 设置浏览器和 Cookie 时出错: {str(e)}")
        traceback.print_exc()
        send_notification("环境异常", f"环境初始化出错: {str(e)}")
        return None

def click_v2ex_sign(driver):
    """
    定位签到参数并模拟请求
    """
    global V2EX_USER  
    try:
        print("📂 正在跳转至 V2EX 签到任务中心...")
        driver.get('https://www.v2ex.com/mission/daily')
        time.sleep(5)
        
        current_html = driver.page_source
        
        # 尝试获取用户名
        match = re.search(r'href="/member/([a-zA-Z0-9_\-]+)"', current_html)
        if match:
            V2EX_USER = match.group(1)
            print(f"👤 成功锁定当前登录用户: {V2EX_USER}")
        
        if '需要先登录' in current_html or 'Sign in' in current_html:
            msg = "❌ 签到失败：检测到未登录状态！说明 Cookie 注入未成功或已失效。"
            print(msg)
            try:
                driver.save_screenshot('v2ex_login_failed.png')
            except:
                pass
            send_notification("签到失败", msg)
            return False
            
        print("🔍 开始查找签到参数...")
        
        # 【核心修改点】直接提取 redeem 链接进行 Get 请求，取代不稳定的 DOM 匹配和模拟点击。
        # V2EX 的签到动作本质上就是访问类似 /mission/daily/redeem?once=41530 这样的链接
        redeem_match = re.search(r'/mission/daily/redeem\?once=\d+', current_html)
        
        if redeem_match:
            redeem_url = "https://www.v2ex.com" + redeem_match.group(0)
            print(f"🎯 成功提取到签到链接: {redeem_url}")
            
            print("🚀 正在直接请求签到动作...")
            # 直接 GET 该 URL 完成签到，无视任何页面的遮挡
            driver.get(redeem_url)
            time.sleep(5)
            
            # 验证签到后状态
            result_html = driver.page_source
            check_redeem = re.search(r'/mission/daily/redeem\?once=\d+', result_html)
            
            # 如果请求跳转后，原页面中的 redeem 链接已经不存在，代表被消耗掉了，即签到成功
            if not check_redeem:
                msg = "🏆 🏆 恭喜你！V2EX 模拟签到成功通关！"
                print(msg)
                send_notification("签到成功", msg)
                return True
            else:
                msg = "⚠️ 警告：已请求签到链接，但页面似乎未成功刷新状态。"
                print(msg)
                send_notification("签到状态未知", msg)
                return False
        else:
            # 如果没有找到 redeem 链接，说明不需要（或不能）签到。
            # 这里加入了截图中的关键标识“领取今日的登录奖励”来进行兜底判断，确保不会误判。
            if '领取今日的登录奖励' in current_html:
                msg = "❌ 签到失败：页面侧边栏显示未签到，但脚本无法提取到 once 参数。可能是 V2EX 更新了验证机制。"
                print(msg)
                send_notification("签到异常", msg)
                return False
            else:
                # 既没有 redeem 链接，侧边栏也没有“领取今日的登录奖励”，这才是真正的已签到
                msg = "🎉 提示：今天已经签到过啦，无需重复操作！！！"
                print(msg)
                send_notification("每日签到", msg)
                return True

    except Exception as e:
        msg = f"💥 签到流程中发生异常: {str(e)}"
        print(msg)
        try:
            driver.save_screenshot('v2ex_exception.png')
        except:
            pass
        traceback.print_exc()
        send_notification("签到异常", msg)
        return False

if __name__ == "__main__":
    print("---------- V2EX 模拟点击签到任务开始 ----------")
    driver = setup_driver_and_cookies()
    if driver:
        click_v2ex_sign(driver)
        print("👋 正在关闭浏览器，释放系统内存...")
        driver.quit()
    else:
        print("❌ 浏览器运行环境初始化失败。")
    print("---------- V2EX 模拟点击签到任务结束 ----------")
