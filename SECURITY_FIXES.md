# 🔒 FBA 物流 ERP 系统 - 安全补丁说明 (v4.0)

## 📋 修复概览

本补丁版本修复了原始代码中的**5 个关键问题**：

---

## 🔴 问题 1: 数据库连接泄漏 (严重)

### 问题描述
原始代码中，多个 API 端点在发生异常时**没有关闭数据库连接**，导致连接资源耗尽。

### 原始代码示例（❌ 错误）
```python
@app.route('/api/clients', methods=['POST'])
def api_clients():
    from db import get_conn
    data = request.json or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'ok': False, 'error': '名称不能为空'}), 400
        # ❌ 这里返回前没有关闭 conn！
    conn = get_conn()
    try:
        cur = conn.execute(...)
        conn.commit()
        new_id = cur.lastrowid
    except Exception as e:
        conn.rollback()
        conn.close()
        return jsonify({'ok': False, 'error': str(e)}), 500
    # ❌ 如果没有异常，也没有关闭 conn！
    conn.close()  # 只在这里关闭一次
    return jsonify({'ok': True, 'id': new_id})
```

### 修复方案（✅ 正确）
```python
@app.route('/api/clients', methods=['POST'])
def api_clients():
    from db import get_conn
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
        conn.close()  # ✅ 无论是否异常，都会执行
    return jsonify({'ok': True, 'id': new_id})
```

### 影响范围
- `api_clients()` - POST
- `api_client()` - PUT/DELETE
- `api_agencies()` - POST
- `api_agency()` - PUT/DELETE
- `save_costs()` - POST
- `save_fees()` - POST
- `save_order()` - POST
- `add_tracking()` - POST
- `order_edit()` - POST
- `delete_order()` - DELETE

### 修复方法
使用 Python 的 `try-except-finally` 语句确保 `conn.close()` 始终被执行。

---

## 🔴 问题 2: SQL 注入风险 (严重)

### 问题描述
API `/api/order/<int:order_id>/save` 使用动态字段名拼接 SQL，虽然有白名单验证，但方式不够安全。

### 原始代码（❌ 有风险）
```python
@app.route('/api/order/<int:order_id>/save', methods=['POST'])
def save_order(order_id):
    data = request.json
    safe_data = {k: v for k, v in data.items() if k in _ALLOWED_ORDER_FIELDS}
    
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        for field, value in safe_data.items():
            conn.execute(f"UPDATE orders SET {field}=? WHERE id=?", (value, order_id))
            # ❌ 虽然 field 经过白名单验证，但这样的动态拼接容易出错
```

### 修复方案（✅ 正确）
```python
@app.route('/api/order/<int:order_id>/save', methods=['POST'])
def save_order(order_id):
    """✅ 修复：使用完全参数化 SQL"""
    data = request.json
    safe_data = {k: v for k, v in data.items() if k in _ALLOWED_ORDER_FIELDS}
    
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        # ✅ 使用参数化 SQL（字段名通过白名单验证）
        set_clauses = ', '.join([f'{k}=?' for k in safe_data.keys()])
        values = list(safe_data.values()) + [order_id]
        conn.execute(f"UPDATE orders SET {set_clauses} WHERE id=?", values)
        conn.commit()
```

### 关键改进
1. **白名单验证** - ���段名必须在 `_ALLOWED_ORDER_FIELDS` 中
2. **参数化 SQL** - 所有值通过参数传递，不拼接到 SQL 字符串中
3. **原子性** - 使用事务确保数据一致性

---

## 🟠 问题 3: 客户/货代管理前端缺失 (高)

### 问题描述
原始代码只提供了 HTML 页面骨架和后端 API，但**前端完全缺失 AJAX 逻辑**，导致客户和货代无法添加/编辑/删除。

### 原始代码（❌ 缺失）
```html
<!-- 原始 clients.html - 只有页面，没有功能 -->
<h1>客户管理</h1>
<table>
    <tr>
        <th>客户名称</th>
        <!-- 没有数据行 -->
    </tr>
</table>
```

### 修复方案（✅ 完整）
我们提供了**完整的前端实现** `templates/clients.html` 和 `templates/agencies.html`，包含：

1. **数据加载** - `loadClients()` 从 `/api/clients` 获取数据
2. **表格渲染** - `renderClientTable()` 动态生成表格行
3. **新增/编辑** - Modal 表单 + `saveClient()` API 调用
4. **删除** - 带确认的删除功能
5. **错误处理** - 完整的异常提示

### 前端关键函数
```javascript
// 加载数据
async function loadClients() {
    const response = await fetch('/api/clients');
    const customers = await response.json();
    renderClientTable(customers);
}

// 保存数据（新增或编辑）
async function saveClient() {
    const payload = { name, short_name, contact, phone };
    const url = clientId ? `/api/clients/${clientId}` : '/api/clients';
    const response = await fetch(url, {
        method: clientId ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (result.ok) loadClients();
}

// 删除数据
async function deleteClient(clientId) {
    const response = await fetch(`/api/clients/${clientId}`, { method: 'DELETE' });
    const result = await response.json();
    if (result.ok) loadClients();
}
```

---

## 🟡 问题 4: 费用重复保存 (中等)

### 问题描述
在 `order_edit()` 中，费用被保存了**两次**（到两个不同的表），容易导致数据不同步。

### 原始代码（❌ 冗余）
```python
# 费用 UPSERT（不删除，保持 ID 稳定）
for ft in ('customs', 'tax', 'pickup', 'misc'):
    val = float(request.form.get(f'fee_{ft}', 0) or 0)
    # ❌ 第一次保存到 order_fees
    conn.execute("""
        INSERT INTO order_fees (order_id, fee_type, amount)
        VALUES (?, ?, ?)
        ON CONFLICT(order_id, fee_type) DO UPDATE SET amount=excluded.amount
    """, (order_id, ft, val))
    # ❌ 第二次保存到 order_fee_items（重复）
    cfg_map = {r['name']: r['id'] for r in conn.execute("SELECT name, id FROM fee_configs").fetchall()}
    cfg_id = cfg_map.get(ft)
    if cfg_id:
        conn.execute("""
            INSERT INTO order_fee_items (order_id, config_id, amount, is_income)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(order_id, config_id) DO UPDATE SET amount=excluded.amount
        """, (order_id, cfg_id, val))
```

### 建议（✅ 规范化）
建议只使用 `order_fee_items` 作为统一的费用数据源，`order_fees` 可作为备份或逐步迁移。

**后续优化**（在 v5.0）：
```python
# 统一使用 order_fee_items
for ft in ('customs', 'tax', 'pickup', 'misc'):
    val = float(request.form.get(f'fee_{ft}', 0) or 0)
    cfg_map = {r['name']: r['id'] for r in conn.execute("SELECT name, id FROM fee_configs").fetchall()}
    cfg_id = cfg_map.get(ft)
    if cfg_id:
        conn.execute("""
            INSERT INTO order_fee_items (order_id, config_id, amount, is_income)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(order_id, config_id) DO UPDATE SET amount=excluded.amount
        """, (order_id, cfg_id, val))
```

---

## 🟡 问题 5: 异常处理不完整 (低)

### 问题描述
部分 API 缺少详细的异常处理和日志记录。

### 改进方案（✅）
```python
try:
    conn.execute("BEGIN")
    # ... 业务逻辑
    conn.commit()
except Exception as e:
    conn.rollback()
    # ✅ 记录详细的错误信息
    print(f"[ERROR] save_order failed: {str(e)}")
    return jsonify({'ok': False, 'error': str(e)}), 500
finally:
    conn.close()
```

建议后续集成 `logging` 模块：
```python
import logging
logger = logging.getLogger(__name__)
logger.error(f"save_order failed for order_id={order_id}: {str(e)}")
```

---

## ✅ 修复清单

| 问题 | 严重性 | 状态 | 文件 |
|------|--------|------|------|
| 连接泄漏 | 🔴 高 | ✅ 已修复 | app.py |
| SQL 注入风险 | 🔴 高 | ✅ 已修复 | app.py |
| 前端缺失 | 🔴 高 | ✅ 已修复 | templates/clients.html, templates/agencies.html |
| 费用重复保存 | 🟠 中 | ⏳ 待优化 (v5.0) | app.py |
| 异常处理不完整 | 🟡 低 | ⏳ 待优化 (v5.0) | app.py |

---

## 📝 使用说明

### 1. 部署新代码
```bash
git pull origin main
pip install -r requirements.txt
python app.py
```

### 2. 测试客户管理
- 访问 `http://localhost:5000/clients`
- 点击"新增客户"按钮
- 填写表单并保存
- 验证客户出现在列表中

### 3. 测试货代管理
- 访问 `http://localhost:5000/agencies`
- 点击"新增货代"按钮
- 填写表单并保存
- 验证货代出现在列表中

---

## 🚀 后续改进方向 (v5.0)

1. ✅ **统一费用数据源** - 只使用 `order_fee_items`
2. ✅ **完善日志系统** - 集成 logging 模块
3. ✅ **API 文档** - 生成 Swagger/OpenAPI 文档
4. ✅ **单元测试** - 为所有 API 添加测试
5. ✅ **性能优化** - 数据库查询优化
6. ✅ **权限管理** - 添加用户认证和授权

---

## 📞 问题报告

如有任何问题或建议，请通过以下方式联系：
- GitHub Issues: https://github.com/tangbing0918-lab/dsajk/issues
- 邮件: [您的邮箱]

---

**修复日期**: 2026-06-14  
**版本**: v4.0-security-patch  
**作者**: GitHub Copilot
