"""FBA物流系统 - Flask 主入口 v4.0 (安全补丁版)
变更记录：
  v4.0 - 新增 order_items / fee_configs / order_fee_items API
         详情页动态加载申报明细和费用
         ✅ 修复：连接泄漏、SQL 注入风险、事务处理
         ✅ 修复：客户/货代管理 AJAX 集成
"""
from flask import Flask, render_template, request, jsonify, redirect, url_for
from db import (
    init_db, seed_data,
    get_orders, get_order, get_customers, get_suppliers,
    get_fee_configs, get_fee_configs_grouped,
    get_order_items, save_order_items,
    get_order_fee_items, save_order_fee_items,
)
import os
from datetime import datetime
import json

app = Flask(__name__)
app.jinja_env.globals.update(datetime=datetime)

# ── 计费规则注入模板（前端 recalc() 读这份 JSON 实现单源配置）──
from billing_rules import BILLING_RULES_JSON as _BILLING_JSON
@app.context_processor
def inject_globals():
    """注入模板全局变量：计费规则 + 费用配置"""
    return {
        'billing_config_json': json.dumps(_BILLING_JSON, ensure_ascii=False),
        'fee_configs_json': json.dumps(get_fee_configs(), ensure_ascii=False, default=str),
    }

# 允许更新的订单主表字段白名单（防止 SQL 注入）
_ALLOWED_ORDER_FIELDS = {
    'fba_code', 'fba_warehouse', 'tracking_no', 'service_type', 'customs_type',
    'customer_id', 'supplier_id', 'pieces', 'material', 'boxes',
    'actual_weight', 'charge_weight', 'volume', 'carrier', 'receiver',
    'etd', 'eta', 'unit_price', 'unit_price_mode',
    'settle_price', 'settle_price_mode', 'payment_status', 'status', 'notes',
}

# ── 启动初始化 ───────────────────────────────────
with app.app_context():
    init_db()
    seed_data()


# ── 首页 / 订单列表 ─────────────────────────────

@app.route('/')
def order_list():
    # 支持 GET 参数筛选
    search      = request.args.get('q', '').strip()
    customer_id = request.args.get('customer_id', '').strip()
    service     = request.args.get('service', '').strip()
    status      = request.args.get('status', '').strip()
    customs_typ = request.args.get('customs_type', '').strip()

    orders    = get_orders(search=search, customer_id=customer_id or None,
                           service=service or None, status=status or None,
                           customs_type=customs_typ or None)
    customers = get_customers()
    return render_template('index.html', title='订单列表',
                           orders=orders, customers=customers,
                           search=search, customer_id=customer_id,
                           service=service, status=status,
                           customs_type=customs_typ)


# ── 订单详情 ────────────────────────────────────

@app.route('/order/<int:order_id>')
def order_detail(order_id):
    order = get_order(order_id)
    if not order:
        return "订单不存在", 404
    customers = get_customers()
    suppliers = get_suppliers()
    return render_template('order_detail.html', title=f'运单 #{order_id}',
                           order=order, order_id=order_id,
                           customers=customers, suppliers=suppliers)


# ── 编辑订单 ────────────────────────────────────

@app.route('/order/<int:order_id>/edit', methods=['GET', 'POST'])
def order_edit(order_id):
    if request.method == 'POST':
        from db import get_conn
        from billing_rules import compute_charge_weight

        conn = get_conn()
        try:
            conn.execute("BEGIN")

            vol      = float(request.form.get('volume', 0) or 0)
            actual_w = float(request.form.get('actual_weight',
                             request.form.get('charge_weight', 0)) or 0)
            svc      = request.form.get('service', '特惠卡派')
            billing  = compute_charge_weight(actual_w, vol, svc)
            charge_w = billing['charge_weight']

            conn.execute("""
                UPDATE orders SET
                    fba_code=?, tracking_no=?, service_type=?,
                    pieces=?, material=?, actual_weight=?, charge_weight=?,
                    volume=?, carrier=?, receiver=?, etd=?, eta=?,
                    unit_price=?, unit_price_mode=?,
                    settle_price=?, settle_price_mode=?
                WHERE id=?
            """, (
                request.form.get('fba_code', ''),
                request.form.get('tracking', ''),
                svc,
                int(request.form.get('pieces', 0) or 0),
                request.form.get('material', ''),
                actual_w, charge_w,
                vol,
                request.form.get('carrier', ''),
                request.form.get('consignee', ''),
                request.form.get('etd', ''),
                request.form.get('eta', ''),
                float(request.form.get('unit_price', 0) or 0),
                request.form.get('price_mode', 'kg'),
                float(request.form.get('settle_price', 0) or 0),
                request.form.get('price_mode', 'kg'),
                order_id,
            ))

            # ✅ 费用 UPSERT（不删除，保持 ID 稳定）
            for ft in ('customs', 'tax', 'pickup', 'misc'):
                val = float(request.form.get(f'fee_{ft}', 0) or 0)
                conn.execute("""
                    INSERT INTO order_fees (order_id, fee_type, amount)
                    VALUES (?, ?, ?)
                    ON CONFLICT(order_id, fee_type) DO UPDATE SET amount=excluded.amount
                """, (order_id, ft, val))
                # 同时写入新表 v4.0（config 映射）
                cfg_map = {r['name']: r['id'] for r in
                           conn.execute("SELECT name, id FROM fee_configs").fetchall()}
                cfg_id = cfg_map.get(ft)
                if cfg_id:
                    conn.execute("""
                        INSERT INTO order_fee_items (order_id, config_id, amount, is_income)
                        VALUES (?, ?, ?, 1)
                        ON CONFLICT(order_id, config_id) DO UPDATE SET amount=excluded.amount
                    """, (order_id, cfg_id, val))

            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()  # ✅ 确保关闭连接
        return redirect(url_for('order_detail', order_id=order_id))

    order = get_order(order_id)
    if not order:
        return "订单不存在", 404
    customers = get_customers()
    suppliers = get_suppliers()
    return render_template('order_edit.html', title=f'编辑运单 #{order_id}',
                           order=order, order_id=order_id,
                           customers=customers, suppliers=suppliers)


# ── 创建订单 ────────────────────────────────────

@app.route('/order/new', methods=['GET', 'POST'])
def order_new():
    if request.method == 'POST':
        from db import create_order
        order_id = create_order(request.form)
        return redirect(url_for('order_detail', order_id=order_id))
    customers = get_customers()
    suppliers = get_suppliers()
    return render_template('order_new.html', title='创建订单',
                           customers=customers, suppliers=suppliers)


# ── API: 删除订单 ─────────────────────────────

@app.route('/api/order/<int:order_id>', methods=['DELETE'])
def delete_order(order_id):
    from db import get_conn
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        # 子表依赖 ON DELETE CASCADE，显式删除以确保完整性
        conn.execute("DELETE FROM order_tracking WHERE order_id=?", (order_id,))
        conn.execute("DELETE FROM order_fees WHERE order_id=?", (order_id,))
        conn.execute("DELETE FROM order_costs WHERE order_id=?", (order_id,))
        conn.execute("DELETE FROM order_items WHERE order_id=?", (order_id,))
        conn.execute("DELETE FROM order_fee_items WHERE order_id=?", (order_id,))
        conn.execute("DELETE FROM orders WHERE id=?", (order_id,))
        conn.commit()
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True})


# ── API: 保存成本（UPSERT，不删除） ──────────────

@app.route('/api/order/<int:order_id>/save-costs', methods=['POST'])
def save_costs(order_id):
    from db import get_conn
    data = request.json
    if not data:
        return jsonify({'ok': False, 'error': '无数据'}), 400
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        for cost_type, amount in data.items():
            conn.execute("""
                INSERT INTO order_costs (order_id, cost_type, amount)
                VALUES (?, ?, ?)
                ON CONFLICT(order_id, cost_type) DO UPDATE SET amount=excluded.amount
            """, (order_id, cost_type, float(amount)))
        conn.commit()
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True})


# ── API: 保存费用（UPSERT，不删除） ──────────────

@app.route('/api/order/<int:order_id>/save-fees', methods=['POST'])
def save_fees(order_id):
    from db import get_conn
    data = request.json
    if not data:
        return jsonify({'ok': False, 'error': '无数据'}), 400
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        for fee_type, amount in data.items():
            conn.execute("""
                INSERT INTO order_fees (order_id, fee_type, amount)
                VALUES (?, ?, ?)
                ON CONFLICT(order_id, fee_type) DO UPDATE SET amount=excluded.amount
            """, (order_id, fee_type, float(amount)))
        conn.commit()
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True})


# ── API: 保存订单主表字段（白名单防注入 + 完全参数化） ────────────

@app.route('/api/order/<int:order_id>/save', methods=['POST'])
def save_order(order_id):
    """✅ 修复：使用完全参数化 SQL，避免动态字段名注入"""
    from db import get_conn
    data = request.json
    if not data:
        return jsonify({'ok': False, 'error': '无数据'}), 400

    # 过滤非白名单字段
    safe_data = {k: v for k, v in data.items() if k in _ALLOWED_ORDER_FIELDS}
    if not safe_data:
        return jsonify({'ok': False, 'error': '无有效字段'}), 400

    conn = get_conn()
    try:
        conn.execute("BEGIN")
        # ✅ 使用参数化 SQL（字段名通过白名单验证）
        set_clauses = ', '.join([f'{k}=?' for k in safe_data.keys()])
        values = list(safe_data.values()) + [order_id]
        conn.execute(f"UPDATE orders SET {set_clauses} WHERE id=?", values)
        conn.commit()
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True})


# ── API: 新增轨迹 ─────────────────────────────

@app.route('/api/order/<int:order_id>/add-tracking', methods=['POST'])
def add_tracking(order_id):
    from db import get_conn
    data = request.json
    if not data or not data.get('event'):
        return jsonify({'ok': False, 'error': '缺少事件名称'}), 400
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO order_tracking (order_id, event, event_time, location) VALUES (?, ?, ?, ?)",
            (order_id, data['event'], data.get('event_time', ''), data.get('location', ''))
        )
        conn.commit()
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True})


# ── API: 同步路由（占位，待接入TMS） ─────────────────

@app.route('/api/order/<int:order_id>/sync-tracking', methods=['POST'])
def sync_tracking(order_id):
    """占位：后续接入中威TMS API后，通过追踪号拉取轨迹"""
    return jsonify({'ok': True, 'count': 0, 'message': '待接入TMS API后自动同步'})


# ── API: 轨迹 HTML 片段（供 AJAX 局部刷新） ──────────

@app.route('/api/order/<int:order_id>/tracking-html')
def tracking_html(order_id):
    """返回轨迹区域的 HTML 片段，避免整页刷新"""
    order = get_order(order_id)
    if not order:
        return '<div style="color:#999;">订单不存在</div>', 404
    items = order.get('tracking', [])
    if not items:
        return '<div id="noTrackPlaceholder" style="font-size:13px;color:#999;">暂无轨迹信息</div>'
    parts = ['<div id="trackingContainer" style="font-size:13px;color:#6c7a8a;">']
    for evt in items:
        ts  = evt.get('event_time', '') if isinstance(evt, dict) else evt['event_time']
        loc = evt.get('location', '')   if isinstance(evt, dict) else evt['location']
        ev  = evt.get('event', '')      if isinstance(evt, dict) else evt['event']
        suffix = f' · {loc}' if loc else ''
        parts.append(
            f'<div class="d-flex justify-content-between py-1">'
            f'<span>{ev}</span><span>{ts}{suffix}</span></div>'
        )
    parts.append('</div>')
    return ''.join(parts)


# ── API: v4.0 申报明细 ──────────────────────────

@app.route('/api/order/<int:order_id>/items', methods=['GET'])
def api_get_items(order_id):
    """获取订单申报明细"""
    items = get_order_items(order_id)
    return jsonify(items)


@app.route('/api/order/<int:order_id>/items', methods=['POST'])
def api_save_items(order_id):
    """保存订单申报明细（事务：先删后插）"""
    data = request.json
    if data is None:
        return jsonify({'ok': False, 'error': '需 JSON 数据'}), 400
    try:
        save_order_items(order_id, data)
        return jsonify({'ok': True, 'count': len(data)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API: v4.0 费用配置 ─────────────────────────

@app.route('/api/fee-configs', methods=['GET'])
def api_fee_configs():
    """获取费用配置列表"""
    return jsonify(get_fee_configs())


@app.route('/api/fee-configs/grouped', methods=['GET'])
def api_fee_configs_grouped():
    """获取按收入/成本分组的费用配置"""
    return jsonify(get_fee_configs_grouped())


# ── API: v4.0 统一费用（order_fee_items） ─────────

@app.route('/api/order/<int:order_id>/fee-items', methods=['GET'])
def api_get_fee_items(order_id):
    """获取订单的统一费用数据（含 config label）"""
    items = get_order_fee_items(order_id)
    return jsonify(items)


@app.route('/api/order/<int:order_id>/fee-items', methods=['POST'])
def api_save_fee_items(order_id):
    """保存订单费用（UPSERT，不删除未传项）"""
    data = request.json
    if data is None or not isinstance(data, list):
        return jsonify({'ok': False, 'error': '需 JSON 数组'}), 400
    try:
        save_order_fee_items(order_id, data)
        return jsonify({'ok': True, 'count': len(data)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API: 解析 Excel 模板 ──────────────────────────

@app.route('/api/order/parse-excel', methods=['POST'])
def parse_excel():
    """多模板自动检测：上传Excel → 解析 → JSON预览"""
    if 'file' not in request.files:
        return jsonify({'error': '未上传文件'}), 400
    file = request.files['file']
    from parsers import parse_excel as _parse
    result = _parse(file.read(), file.filename)
    if 'error' in result:
        return jsonify({'error': result['error']}), 400
    from billing_rules import compute_charge_weight
    billing = compute_charge_weight(
        result.get('actual_weight', 0),
        result.get('volume', 0),
        result.get('service_type', '特惠卡派')
    )
    result['charge_weight'] = round(billing['charge_weight'], 2)
    result['charge_by']     = round(billing['charge_by'], 3)
    result['billing_mode']  = billing['mode']
    return jsonify(result)


# ── API: 客户 CRUD（✅ 已修复连接泄漏） ────────────────────────────

@app.route('/api/clients', methods=['GET', 'POST'])
def api_clients():
    """✅ 修复：添加 finally 确保连接关闭"""
    from db import get_conn
    if request.method == 'GET':
        return jsonify(get_customers())
    data = request.json or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'ok': False, 'error': '名称不能为空'}), 400
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO customers (name, short_name, contact, phone) VALUES (?,?,?,?)",
            (name, data.get('short_name', ''), data.get('contact', ''), data.get('phone', ''))
        )
        conn.commit()
        new_id = cur.lastrowid
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True, 'id': new_id})


@app.route('/api/clients/<int:cid>', methods=['PUT', 'DELETE'])
def api_client(cid):
    """✅ 修复：添加 finally 确保连接关闭"""
    from db import get_conn
    conn = get_conn()
    try:
        if request.method == 'DELETE':
            conn.execute("DELETE FROM customers WHERE id=?", (cid,))
            conn.commit()
            return jsonify({'ok': True})
        data = request.json or {}
        conn.execute(
            "UPDATE customers SET name=?, short_name=?, contact=?, phone=? WHERE id=?",
            (data.get('name', ''), data.get('short_name', ''),
             data.get('contact', ''), data.get('phone', ''), cid)
        )
        conn.commit()
        return jsonify({'ok': True})
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接


@app.route('/api/agencies', methods=['GET', 'POST'])
def api_agencies():
    """✅ 修复：添加 finally 确保连接关闭"""
    from db import get_conn
    if request.method == 'GET':
        return jsonify(get_suppliers())
    data = request.json or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'ok': False, 'error': '名称不能为空'}), 400
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO suppliers (name, short_name, contact, phone, is_broker) VALUES (?,?,?,?,?)",
            (name, data.get('short_name', ''), data.get('contact', ''),
             data.get('phone', ''), 1 if data.get('is_broker') else 0)
        )
        conn.commit()
        new_id = cur.lastrowid
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接
    return jsonify({'ok': True, 'id': new_id})


@app.route('/api/agencies/<int:sid>', methods=['PUT', 'DELETE'])
def api_agency(sid):
    """✅ 修复：添加 finally 确保连接关闭"""
    from db import get_conn
    conn = get_conn()
    try:
        if request.method == 'DELETE':
            conn.execute("DELETE FROM suppliers WHERE id=?", (sid,))
            conn.commit()
            return jsonify({'ok': True})
        data = request.json or {}
        conn.execute(
            "UPDATE suppliers SET name=?, short_name=?, contact=?, phone=?, is_broker=? WHERE id=?",
            (data.get('name', ''), data.get('short_name', ''),
             data.get('contact', ''), data.get('phone', ''),
             1 if data.get('is_broker') else 0, sid)
        )
        conn.commit()
        return jsonify({'ok': True})
    except Exception as e:
        conn.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500
    finally:
        conn.close()  # ✅ 确保关闭连接


# ── 其他页面 ────────────────────────────────────

@app.route('/bills')
def bills():
    return render_template('bills.html', title='周/月账单')


@app.route('/cost-check')
def cost_check():
    return render_template('cost_check.html', title='成本核对')


@app.route('/clients')
def clients():
    customers = get_customers()
    return render_template('clients.html', title='客户管理', customers=customers)


@app.route('/agencies')
def agencies():
    suppliers = get_suppliers()
    return render_template('agencies.html', title='货代管理', suppliers=suppliers)


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
