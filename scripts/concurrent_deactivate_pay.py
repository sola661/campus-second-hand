"""
买 vs 卖 并发测试：卖家下架 与 买家支付 同时发生（同一商品）

用法：
  1. 另开终端：python manage.py runserver
  2. python scripts/concurrent_deactivate_pay.py

断言只看结果是否合法，不看谁赢：
  - 商品最终必须已下架（两边至少有一个改成功）
  - 订单状态只能是 paid 或 cancelled，不能停在 pending
  - 不能出现 HTTP 500（出现即可能是死锁）
  - 不能出现「订单 cancelled 但商品仍在架」的矛盾状态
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
    buyer = ensure_user('buyer_a')

    seller_sess = login(seller)
    buyer_sess = login(buyer)

    problems = {"商品仍在架": 0, "订单挂起": 0, "500错误": 0, "矛盾状态": 0}
    winners = {"买家赢": 0, "卖家赢": 0, "都失败": 0}

    for i in range(ROUNDS):
        good = Goods.objects.create(
            title=f'抢单测试{i}', description='x', price=1,
            user=seller, is_active=True)
        order = Orders.objects.create(
            order_sn=f'D{i}', price=1, goods=good, user=buyer)

        barrier = threading.Barrier(2)
        codes = {}

        def do_pay():
            op, jar = buyer_sess
            barrier.wait(timeout=10)
            codes['pay'] = post(op, jar, '/orders/my/',
                                {'order_id': order.id, 'action': 'pay'})

        def do_deactivate():
            op, _ = seller_sess
            barrier.wait(timeout=10)
            codes['off'] = get(op, f'/goods/deactivate/{good.id}/')

        ts = [threading.Thread(target=do_pay), threading.Thread(target=do_deactivate)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

        good.refresh_from_db()
        order.refresh_from_db()

        if good.is_active:
            problems["商品仍在架"] += 1
        if order.status == 'pending':
            problems["订单挂起"] += 1
        if 500 in codes.values():
            problems["500错误"] += 1
        if order.status == 'cancelled' and good.is_active:
            problems["矛盾状态"] += 1

        if order.status == 'paid':
            winners["买家赢"] += 1
        elif order.status == 'cancelled':
            winners["卖家赢"] += 1
        else:
            winners["都失败"] += 1

        print(f"round {i + 1:02d}: pay={codes.get('pay')} off={codes.get('off')} "
              f"goods_active={good.is_active} order={order.status}")

        Orders.objects.filter(goods=good).delete()
        good.delete()

    print("\n===== 结果 =====")
    for k, v in problems.items():
        print(f"  {k}: {v} 次")
    print("  ---")
    for k, v in winners.items():
        print(f"  {k}: {v} 次")
    print("\n" + ("通过：并发结果一致" if sum(problems.values()) == 0 else "存在异常，需排查"))


if __name__ == '__main__':
    main()
