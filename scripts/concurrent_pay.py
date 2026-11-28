"""
买 vs 买 并发测试：两个买家同时支付同一商品

用法：
  1. 另开终端：python manage.py runserver
  2. python scripts/concurrent_pay.py

断言只看不变式，不看谁赢：
  - 同一商品最多一条 paid 订单（超卖 = 出现两条）
  - 不能出现 HTTP 500
"""
import os
import sys
import threading
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# 允许从 scripts/ 目录直接运行：把项目根目录加入 import 路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'campus_second_hand.settings')
django.setup()

from django.contrib.auth.models import User
from goods.models import Goods
from orders.models import Orders

BASE = 'http://127.0.0.1:8000'
ROUNDS = 20
PWD = 'Pass1234'


# ---------------- HTTP 会话 ----------------
def new_session():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar


def csrf(jar):
    for c in jar:
        if c.name == 'csrftoken':
            return c.value
    return ''


def status_of(opener, req):
    """返回状态码，4xx/5xx 不抛异常"""
    try:
        with opener.open(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def get(opener, path):
    return status_of(opener, urllib.request.Request(BASE + path, headers={'Referer': BASE}))


def post(opener, jar, path, data):
    data = dict(data)
    data['csrfmiddlewaretoken'] = csrf(jar)
    req = urllib.request.Request(
        BASE + path,
        data=urllib.parse.urlencode(data).encode(),
        method='POST',
        headers={'Referer': BASE, 'X-CSRFToken': data['csrfmiddlewaretoken']})
    return status_of(opener, req)


def ensure_user(name):
    u, _ = User.objects.get_or_create(username=name)
    u.set_password(PWD)
    u.save()
    return u


def login(user):
    op, jar = new_session()
    get(op, '/login/')                       # 先拿 csrftoken
    post(op, jar, '/login/', {'username': user.username, 'password': PWD})
    return op, jar


# ---------------- 主流程 ----------------
def main():
    seller = ensure_user('seller_t')
    buyers = [ensure_user('buyer_a'), ensure_user('buyer_b')]
    sessions = [login(u) for u in buyers]

    double_win = 0
    err500 = 0

    for i in range(ROUNDS):
        # 一件商品 + 两个买家各一笔待付款订单
        good = Goods.objects.create(
            title=f'超卖测试{i}', description='x', price=1,
            user=seller, is_active=True)
        orders = [Orders.objects.create(order_sn=f'S{i}{n}', price=1,
                                        goods=good, user=b)
                  for n, b in enumerate(buyers)]

        barrier = threading.Barrier(2)
        codes = {}

        def pay(idx):
            op, jar = sessions[idx]
            barrier.wait(timeout=10)         # 两个请求对齐后同时发出
            codes[idx] = post(op, jar, '/orders/my/',
                              {'order_id': orders[idx].id, 'action': 'pay'})

        ts = [threading.Thread(target=pay, args=(n,)) for n in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

        paid = Orders.objects.filter(goods=good, status='paid').count()
        if paid > 1:
            double_win += 1
        if 500 in codes.values():
            err500 += 1

        print(f"round {i + 1:02d}: pay={codes} paid={paid}")

        Orders.objects.filter(goods=good).delete()
        good.delete()

    print("\n===== 结果 =====")
    print(f"  双成功（超卖）: {double_win} 次")
    print(f"  500 错误: {err500} 次")
    print("\n" + ("通过：同一商品最多一条 paid 订单" if double_win == 0 and err500 == 0
                  else "失败：存在超卖或异常"))


if __name__ == '__main__':
    main()
