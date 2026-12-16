"""
批量造商品数据，用于压测 / 索引验证。

用法：
  python scripts/seed_goods.py --count 1000
  python scripts/seed_goods.py --count 10000
  python scripts/seed_goods.py --count 1000 --no-image
  python scripts/seed_goods.py --clean

说明：
  - 复用 media/goods 里已有的图片，只写路径，不复制文件
  - bulk_create 分批插入，比逐条 save 快几十倍
  - 标题统一以「压测商品」开头，--clean 只删这些，不碰真实数据
  - create_time 是 auto_now_add，脚本不赋值（赋值会被覆盖）
"""
import argparse
import os
import random
import sys
import time
from pathlib import Path

# 允许在 scripts/ 目录下直接运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'campus_second_hand.settings')
django.setup()

from django.conf import settings
from django.contrib.auth.models import User
from goods.models import Category, Goods

PREFIX = '压测商品'
BATCH = 1000


def list_images():
    """返回 media/goods 下已有图片的相对路径，如 'goods/xxx.jpg'"""
    img_dir = Path(settings.MEDIA_ROOT) / 'goods'
    if not img_dir.exists():
        return []
    exts = {'.jpg', '.jpeg', '.png', '.webp'}
    return [
        f'goods/{p.name}'
        for p in img_dir.iterdir()
        if p.is_file() and p.suffix.lower() in exts
    ]


def ensure_base_data():
    """压测用的卖家和分类，存在就复用"""
    seller, _ = User.objects.get_or_create(username='seed_seller')
    if seller.has_usable_password():
        seller.set_unusable_password()
        seller.save(update_fields=['password'])

    cat = Category.objects.filter(name='压测分类').first()
    if cat is None:
        cat = Category.objects.create(name='压测分类', desc='压测用，可删除')
    return seller, cat


def clean():
    deleted, _ = Goods.objects.filter(title__startswith=PREFIX).delete()
    print(f'已删除 {deleted} 条压测数据')
    print(f'剩余压测数据：{Goods.objects.filter(title__startswith=PREFIX).count()} 条')


def seed(count, use_image):
    if not settings.DEBUG:
        print('⚠️  当前 DEBUG=False，看起来是生产环境。')
        print('    这会往数据库写入大量假数据，并直接出现在首页。')
        print('    确认要执行，请追加 --force')
        return

    seller, cat = ensure_base_data()
    images = list_images() if use_image else []
    print(f'可用图片：{len(images)} 张')

    before = Goods.objects.count()
    t0 = time.time()
    batch = []

    for i in range(count):
        batch.append(Goods(
            title=f'{PREFIX}{i:06d}',
            description='压测数据，可删除',
            price=9.9,
            user=seller,
            category=cat,
            is_active=True,
            # 有图就随机复用一张，没有就留空（模板走占位图）
            image=random.choice(images) if images else '',
        ))
        if len(batch) >= BATCH:
            Goods.objects.bulk_create(batch)
            batch.clear()
            print(f'  已插入 {i + 1} / {count}')

    if batch:
        Goods.objects.bulk_create(batch)

    cost = time.time() - t0
    after = Goods.objects.count()
    print(f'\n插入 {count} 条，用时 {cost:.2f}s（{count / cost:.0f} 条/秒）')
    print(f'商品总数：{before} → {after}')
    print(f'压测数据总量：{Goods.objects.filter(title__startswith=PREFIX).count()} 条')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, default=10000)
    ap.add_argument('--clean', action='store_true')
    ap.add_argument('--no-image', action='store_true')
    ap.add_argument('--force', action='store_true', help='DEBUG=False 时仍允许执行')
    args = ap.parse_args()

    if args.clean:
        clean()
    else:
        seed(args.count, use_image=not args.no_image)


if __name__ == '__main__':
    main()
