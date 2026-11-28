from urllib.parse import urlencode
from django.db import transaction
from django.http import JsonResponse, Http404
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from datetime import timedelta
import time
import random

from goods.models import Goods
from .models import Orders


def generate_order_sn():
    return f'ORD{int(time.time())}{random.randint(1000, 9999)}'

@login_required #装饰器：确保用户已登录
def orders_list(request):
    try:
        # 订单是私有数据：只返回当前登录用户自己的订单，防止全平台订单被任意拉取,filter()方法用于筛选数据，只能是该用户的订单数据；
        orders = Orders.objects.filter(user=request.user).values('order_sn','price','status','create_time','goods__title','user__username')
        orders_data = []
        for order in orders:
            orders_item = {
                'order_sn': order['order_sn'],
                'price': str(order['price']),
                'status': str(order['status']),
                'create_time': order['create_time'].strftime('%Y-%m-%d %H:%M:%S'),
                'goods': order['goods__title'],
                'user': order['user__username']
            }
            orders_data.append(orders_item)
        return JsonResponse({
            'code': 200,
            'msg': '订单查询成功',
            'data': orders_data,
            'count': len(orders_data)
        },json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        return JsonResponse({
            'code': 500,
            'msg':f'订单查询失败：{str(e)}',
            'data': [],
            'count': 0
        },json_dumps_params={'ensure_ascii': False})


@login_required
def orders(request, good_id):
    good = get_object_or_404(Goods, id=good_id)

    if request.method == 'POST':
        # 卖家不能购买自己发布的商品
        if good.user == request.user:
            messages.error(request, '不能购买自己发布的商品')
            return redirect('goods:category', good_id=good_id)

        if not good.is_active:
            messages.error(request, '该商品已售空')
            return redirect('goods:goods')

        # 同一买家对同一商品已有待付款订单时拒绝重复下单
        if Orders.objects.filter(user=request.user, goods=good, status='pending').exists():
            messages.error(request, '您已有该商品的待付款订单，请到我的订单中继续支付')
            return redirect('orders:my_orders')

        Orders.objects.create(
            order_sn=generate_order_sn(),
            price=good.price,
            status='pending',
            goods=good,
            user=request.user
        )
        return redirect('orders:my_orders')

    return redirect('goods:category', good_id=good_id)


@login_required
def my_orders(request):
    if request.method == 'POST':
        order_id = request.POST.get('order_id')
        action = request.POST.get('action', 'pay')

        # ==================== 支付 ====================
        if action == 'pay':
            with transaction.atomic():
                # 锁订单行：防同一订单被连点，也防与"取消"并发
                order = (Orders.objects
                         .select_for_update()
                         .filter(id=order_id, user=request.user)
                         .first())
                if order is None:
                    raise Http404

                # 状态检查必须放在锁内，锁外检查等于没检查
                if order.status != 'pending':
                    messages.error(request, '订单状态已变更，请刷新页面')
                    return redirect('orders:my_orders')

                # 条件更新：判断和写入在同一条 SQL 里完成，返回影响行数
                # 1 = 抢到商品；0 = 已被他人买走 或 卖家已下架
                won = Goods.objects.filter(
                    id=order.goods_id, is_active=True
                ).update(is_active=False)

                if not won:
                    order.status = 'cancelled'
                    order.save(update_fields=['status'])
                    messages.error(request, '该商品已被他人购买或已下架，订单已自动取消')
                    return redirect('orders:my_orders')

                order.status = 'paid'
                order.save(update_fields=['status'])

            return redirect(reverse('orders:my_orders') + '?paid=1')

        # ==================== 取消 ====================
        if action == 'cancel':
            with transaction.atomic():
                order = (Orders.objects
                         .select_for_update()
                         .filter(id=order_id, user=request.user)
                         .first())
                if order is None:
                    raise Http404

                if order.status != 'pending':
                    messages.error(request, '订单状态已变更，请刷新页面')
                else:
                    order.status = 'cancelled'
                    order.save(update_fields=['status'])
                    messages.success(request, '订单已取消')

            return redirect('orders:my_orders')

        # ==================== 确认收货 ====================
        if action == 'receive':
            with transaction.atomic():
                order = (Orders.objects
                         .select_for_update()
                         .filter(id=order_id, user=request.user)
                         .first())
                if order is None:
                    raise Http404

                if order.status == 'paid':
                    order.status = 'success'
                    order.save(update_fields=['status'])
                    messages.success(request, '交易完成，感谢使用校园二手交易平台')
                else:
                    messages.error(request, '订单状态已变更，请刷新页面')

            return redirect('orders:my_orders')

        return redirect('orders:my_orders')

    # 惰性取消：进入"我的订单"页时，把超过10分钟未支付的订单自动置为已取消
    cutoff = timezone.now() - timedelta(minutes=5)
    expired_orders = Orders.objects.filter(
        user=request.user,
        status='pending',
        create_time__lt=cutoff
    )
    cancelled_titles = []
    for exp in expired_orders:
        exp.status = 'cancelled'
        exp.save()
        cancelled_titles.append(exp.goods.title)
    # 为每笔超时取消的订单追加一次性提示（messages 读一次即消失，不会重复提示）
    for title in cancelled_titles:
        messages.error(request, f'您下单的「{title}」超时未支付，已自动取消')

    user_orders = Orders.objects.filter(user=request.user).order_by('-create_time')
    context = {
        'orders': user_orders,
        'page_title': '我的订单',
    }
    return render(request, 'my_orders.html', context)
