#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
虚拟商品商城 · 服务器版（仅用 Python 标准库，无需安装任何依赖）
功能：买家看商品/下单填邮箱/下单后跳微信收款码/凭订单号查单；
      卖家密码在服务端校验（PBKDF2 哈希存库），后台管理商品、图片、
      卡密、订单、收款码、改密码。
数据：设置了环境变量 DATABASE_URL（Neon Postgres 连接串）时，
      商品/订单/卡密/图片/收款码都存 Neon，Render 休眠/重启/重新部署不丢；
      没设置时存本地 SQLite（仅适合本地测试，免费档重启会清空）。
运行：python3 server.py   （默认 0.0.0.0:8000，数据在 ./data/）
首次使用：打开 /admin 按提示设置卖家密码（只在未设置时出现）。
"""
import base64, hashlib, hmac, json, mimetypes, os, re, secrets, sqlite3, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, unquote

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
UPLOADS = os.path.join(DATA, "uploads")
DB = os.path.join(DATA, "mall.db")
os.makedirs(UPLOADS, exist_ok=True)
LOCK = threading.Lock()
PORT = int(os.environ.get("PORT", os.environ.get("MALL_PORT", "8000")))

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_PG = bool(DATABASE_URL)
_init_done = False

def _neon_endpoint():
    override = os.environ.get("NEON_SQL_ENDPOINT", "").strip()
    if override: return override
    host = urlparse(DATABASE_URL).hostname or ""
    api_host = re.sub(r"^[^.]+\.", "api.", host, count=1)
    return f"https://{api_host}/sql"

def _pg_query(sql, params):
    # 把 ? 占位符换成 Postgres 的 $1, $2, ...
    n = [0]
    def sub(m):
        n[0] += 1
        return f"${n[0]}"
    pg_sql = re.sub(r"\?", sub, sql)
    body = json.dumps({"query": pg_sql, "params": list(params)}).encode()
    req = urllib.request.Request(_neon_endpoint(), data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Neon-Connection-String": DATABASE_URL,
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"Neon 数据库请求失败（HTTP {e.code}）：{detail}")
    except Exception as e:
        raise RuntimeError(f"Neon 数据库连接失败：{e}")
    if isinstance(data, dict) and data.get("message") and "rows" not in data:
        raise RuntimeError(f"Neon 数据库错误：{data['message']}")
    return data.get("rows", []) if isinstance(data, dict) else []

def _sqlite():
    c = sqlite3.connect(DB, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def q(sql, params=()):
    """查询，返回 dict 列表。"""
    ensure_init()
    if USE_PG:
        return _pg_query(sql, params)
    c = _sqlite()
    try:
        return [dict(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()

def q1(sql, params=()):
    rows = q(sql, params)
    return rows[0] if rows else None

def execute(sql, params=()):
    ensure_init()
    if USE_PG:
        _pg_query(sql, params)
        return
    with LOCK:
        c = _sqlite()
        try:
            c.execute(sql, params); c.commit()
        finally:
            c.close()

def insert_id(sql, params=()):
    """INSERT 并返回新行 id。"""
    ensure_init()
    if USE_PG:
        rows = _pg_query(sql + " RETURNING id", params)
        return rows[0]["id"] if rows else None
    with LOCK:
        c = _sqlite()
        try:
            cur = c.execute(sql, params); c.commit()
            return cur.lastrowid
        finally:
            c.close()

def ensure_init():
    global _init_done
    if _init_done: return
    with LOCK:
        if _init_done: return
        _init_tables()
        _init_done = True

def _init_tables():
    id_col = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    stmts = [
        f"""CREATE TABLE IF NOT EXISTS products(
          id {id_col}, name TEXT NOT NULL,
          price_cents INTEGER NOT NULL DEFAULT 0, stock INTEGER NOT NULL DEFAULT 0,
          description TEXT DEFAULT '', images TEXT DEFAULT '[]',
          created_at BIGINT NOT NULL)""",
        f"""CREATE TABLE IF NOT EXISTS codes(
          id {id_col}, product_id INTEGER NOT NULL,
          code TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0, order_id INTEGER)""",
        f"""CREATE TABLE IF NOT EXISTS orders(
          id {id_col}, order_no TEXT UNIQUE NOT NULL,
          product_id INTEGER NOT NULL, product_name TEXT NOT NULL,
          price_cents INTEGER NOT NULL, email TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT '待付款', code TEXT DEFAULT '',
          created_at BIGINT NOT NULL, sent_at BIGINT)""",
        "CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)",
        "CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, expires BIGINT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS uploads(name TEXT PRIMARY KEY, content_type TEXT, data_b64 TEXT)",
    ]
    # 直接走底层，避免 ensure_init 递归
    if USE_PG:
        for s in stmts: _pg_query(s, ())
        for k, v in [("shop_name", "虚拟商品商城"),
                     ("notice", "下单后请按订单金额扫码付款，付款后卖家会把卡密发到你的邮箱。"),
                     ("wechat_qr", "")]:
            _pg_query("INSERT INTO settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO NOTHING", (k, v))
    else:
        c = _sqlite()
        try:
            for s in stmts: c.execute(s)
            for k, v in [("shop_name", "虚拟商品商城"),
                         ("notice", "下单后请按订单金额扫码付款，付款后卖家会把卡密发到你的邮箱。"),
                         ("wechat_qr", "")]:
                c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO NOTHING", (k, v))
            c.commit()
        finally:
            c.close()

def init_db():
    ensure_init()

def get_setting(k, default=""):
    r = q1("SELECT value FROM settings WHERE key=?", (k,))
    return r["value"] if r and r["value"] is not None else default

def set_setting(k, v):
    execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def check_pw(pw, stored):
    try:
        salt, h = stored.split("$")
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex(), h)
    except Exception:
        return False

def money(cents): return f"¥{cents/100:.2f}"
def esc(s): return (str(s or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

PAGE_CSS = """body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;max-width:720px;margin:0 auto;padding:16px;color:#222}
a{color:#07c160;text-decoration:none}.card{border:1px solid #e5e5e5;border-radius:12px;padding:16px;margin:12px 0}
img{max-width:100%;border-radius:8px}.btn{display:inline-block;background:#07c160;color:#fff;padding:10px 18px;border-radius:8px;border:0;cursor:pointer;font-size:16px}
input,textarea,select{width:100%;padding:10px;margin:6px 0;border:1px solid #ccc;border-radius:8px;font-size:16px;box-sizing:border-box}
.muted{color:#888;font-size:14px}.price{color:#e64340;font-size:20px;font-weight:700}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.thumb{height:140px;object-fit:cover;width:100%}
h1{font-size:22px}"""

def page(title, body):
    return ("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{esc(title)}</title><style>{PAGE_CSS}</style></head><body>{body}</body></html>").encode()

def new_session():
    tok = secrets.token_hex(24)
    execute("INSERT INTO sessions VALUES(?,?)", (tok, int(time.time()) + 12*3600))
    return tok

def authed(handler):
    ck = handler.headers.get("Cookie", "")
    m = re.search(r"session=([0-9a-f]+)", ck)
    if not m: return False
    r = q1("SELECT 1 AS ok FROM sessions WHERE token=? AND expires>?", (m.group(1), int(time.time())))
    return bool(r)

# ---------- 买家页面 ----------
def storefront():
    rows = q("SELECT * FROM products WHERE stock>=0 ORDER BY id DESC")
    shop = get_setting("shop_name"); notice = get_setting("notice")
    cards = ""
    for p in rows:
        imgs = json.loads(p["images"] or "[]")
        img = f"<img class='thumb' src='{esc(imgs[0])}'>" if imgs else "<div class='thumb' style='background:#f0f0f0;display:flex;align-items:center;justify-content:center'>无图片</div>"
        cards += (f"<div class='card'><a href='/product?id={p['id']}'>{img}<h3>{esc(p['name'])}</h3></a>"
                  f"<div class='price'>{money(p['price_cents'])}</div>"
                  f"<div class='muted'>库存 {p['stock']} · {esc(p['description'][:40])}</div></div>")
    if not cards:
        cards = "<p class='muted'>店铺还在上架中，稍后再来看看。</p>"
    body = (f"<h1>{esc(shop)}</h1><p class='muted'>{esc(notice)}</p>"
            f"<div class='grid'>{cards}</div>"
            f"<p><a href='/orders'>查我的订单</a></p>")
    return page(shop, body)

def product_page(pid):
    p = q1("SELECT * FROM products WHERE id=?", (pid,))
    if not p: return page("商品不存在", "<p>商品不存在或已下架。</p><p><a href='/'>回首页</a></p>")
    imgs = json.loads(p["images"] or "[]")
    gallery = "".join(f"<img src='{esc(u)}' style='margin-bottom:8px'>" for u in imgs) or "<p class='muted'>暂无图片</p>"
    body = (f"<p><a href='/'>← 回首页</a></p><h1>{esc(p['name'])}</h1>{gallery}"
            f"<div class='price'>{money(p['price_cents'])}</div><p>库存 {p['stock']}</p>"
            f"<p>{esc(p['description'])}</p>"
            f"<form method='post' action='/api/order'><input type='hidden' name='product_id' value='{p['id']}'>"
            f"<label>邮箱（必填，卡密将发到这个邮箱）</label><input name='email' type='email' required placeholder='例如 your@email.com'>"
            f"<button class='btn' type='submit'>下单并去付款</button></form>"
            f"<p class='muted'>下单后自动跳转到微信收款码页，按订单金额扫码付款。</p>")
    return page(p["name"], body)

def pay_page(order_no):
    o = q1("SELECT * FROM orders WHERE order_no=?", (order_no,))
    if not o: return page("订单不存在", "<p>订单不存在。</p><p><a href='/'>回首页</a></p>")
    qr = get_setting("wechat_qr")
    qr_html = f"<img src='{esc(qr)}' style='max-width:260px'>" if qr else "<p class='muted'>卖家尚未上传微信收款码，请联系卖家。</p>"
    body = (f"<h1>下单成功 · 扫码付款</h1><div class='card'><p>订单号：{esc(o['order_no'])}</p>"
            f"<p>商品：{esc(o['product_name'])}</p><p>应付金额：<span class='price'>{money(o['price_cents'])}</span></p>"
            f"<p class='muted'>请按上面这个订单金额付款（不要按收款码上印的固定金额）。</p>{qr_html}"
            f"<form method='post' action='/api/paid' style='margin-top:12px'><input type='hidden' name='order_no' value='{esc(o['order_no'])}'>"
            f"<button class='btn' type='submit'>我已付款</button></form></div>"
            f"<p><a href='/orders?email={esc(o['email'])}'>查看我的订单</a></p>")
    return page("扫码付款", body)

def orders_page(email):
    rows = []
    if email:
        rows = q("SELECT * FROM orders WHERE email=? ORDER BY id DESC", (email,))
    items = ""
    for o in rows:
        sent = f"已发卡密（{time.strftime('%m-%d %H:%M', time.localtime(int(o['sent_at'])))}）" if o["sent_at"] else "待卖家发卡密到邮箱"
        items += (f"<div class='card'><p>订单号：{esc(o['order_no'])}</p><p>{esc(o['product_name'])} · {money(o['price_cents'])}</p>"
                  f"<p>状态：{esc(o['status'])} · {sent}</p><p class='muted'>下单时间 {time.strftime('%Y-%m-%d %H:%M', time.localtime(int(o['created_at'])))}</p></div>")
    no_orders = "<p class='muted'>没有找到订单，请确认邮箱是否填错。</p>" if email else ""
    body = (f"<h1>查订单</h1><form method='get' action='/orders'><input name='email' type='email' required value='{esc(email)}' placeholder='下单时填的邮箱'>"
            f"<button class='btn' type='submit'>查询</button></form>{items or no_orders}"
            f"<p><a href='/'>回首页</a></p>")
    return page("查订单", body)

# ---------- 管理后台（单页，调 /api/admin/*） ----------
ADMIN_HTML = """<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>卖家管理</title><style>body{font-family:-apple-system,'PingFang SC',sans-serif;max-width:760px;margin:0 auto;padding:16px}
input,textarea,select{width:100%;padding:9px;margin:5px 0;border:1px solid #ccc;border-radius:8px;box-sizing:border-box}
button{background:#07c160;color:#fff;padding:8px 14px;border:0;border-radius:8px;cursor:pointer;margin:2px}
.card{border:1px solid #e5e5e5;border-radius:10px;padding:14px;margin:10px 0}.muted{color:#888;font-size:13px}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{border-bottom:1px solid #eee;padding:6px;text-align:left;word-break:break-all}</style></head>
<body><h1>卖家管理</h1><div id='app'>加载中…</div>
<script>
let S={};
async function api(p,m='GET',b){let o={method:m};if(b){o.headers={'Content-Type':'application/json'};o.body=JSON.stringify(b)}
 let r=await fetch(p,o);return r.json()}
function esc(s){return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;')}
async function load(){let me=await api('/api/admin/me');let a=document.getElementById('app');
 if(!me.ok){a.innerHTML=(me.need_setup?'<h3>首次设置卖家密码</h3><p class=muted>只出现一次，设好后请牢记。</p>':'<h3>卖家登录</h3>')
  +'<input id=pw type=password placeholder=卖家密码><button onclick="login()">'+(me.need_setup?'设置并登录':'登录')+'</button>';
  if(me.need_setup)window._setup=true;return}
 S=me;let prods=await api('/api/admin/products');let ords=await api('/api/admin/orders');
 a.innerHTML=`<p>店铺：${esc(me.shop)} · <button onclick="logout()">退出登录</button></p>
 <div class=card><h3>备份</h3><p class=muted>数据存在 Neon 数据库里，Render 休眠/重启不会丢。备份还是建议定期下载一份存自己手机/电脑上，里面有商品、卡密、订单和图片。</p> <a href='/api/admin/export'><button type=button>下载备份（商品 / 卡密 / 订单 JSON）</button></a></div>
 <div class=card><h3>上架商品</h3><input id=n placeholder=商品名><input id=pr placeholder='价格（元，如 25）' type=number step=0.01>
 <input id=st placeholder='库存' type=number value=100><textarea id=d placeholder=商品描述></textarea>
 <input id=imgs type=file accept='image/*' multiple><p class=muted>图片按选择顺序为图片1、图片2……第一张是主图。先选图，再点上架。</p>
 <button onclick="addProd()">上架商品</button></div>
 <div class=card><h3>商品列表</h3>${prods.map(p=>`<div style="border-top:1px solid #eee;padding:10px 0"><p>${esc(p.name)} · ¥${(p.price_cents/100).toFixed(2)} · 库存${p.stock} · 图片${JSON.parse(p.images||'[]').length}张
 <button onclick="document.getElementById('edit-${p.id}').style.display='block'">修改</button>
 <button onclick="delProd(${p.id})">删除</button></p>
 <div id="edit-${p.id}" style="display:none"><label>商品名</label><input id="en-${p.id}" value="${esc(p.name)}">
 <label>价格（元）</label><input id="epr-${p.id}" type=number step=0.01 value="${(p.price_cents/100).toFixed(2)}">
 <label>库存</label><input id="est-${p.id}" type=number value="${p.stock}">
 <label>商品描述</label><textarea id="ed-${p.id}">${esc(p.description||'')}</textarea>
 <label>替换图片（不选则保留原图，选了就按图片1、图片2…替换全部）</label><input id="eimgs-${p.id}" type=file accept='image/*' multiple>
 <button onclick="editProd(${p.id})">保存修改</button>
 <button onclick="document.getElementById('edit-${p.id}').style.display='none'">取消</button></div></div>`).join('')||'暂无商品'}</div>
 <div class=card><h3>订单（买家邮箱 / 卡密）</h3><table><tr><th>订单号</th><th>商品/金额</th><th>买家邮箱</th><th>状态/卡密</th><th>操作</th></tr>
 ${ords.map(o=>`<tr><td>${esc(o.order_no)}</td><td>${esc(o.product_name)} ¥${(o.price_cents/100).toFixed(2)}</td>
 <td>${esc(o.email)} <button onclick="navigator.clipboard.writeText('${esc(o.email)}')">复制</button></td>
 <td>${esc(o.status)}${o.code?'<br>卡密：'+esc(o.code):''}</td>
 <td>${o.sent_at?'已发':`<button onclick="markSent(${o.id})">标记已发卡密</button>`}</td></tr>`).join('')}</table></div>
 <div class=card><h3>卡密导入</h3><p class=muted>先选商品，再粘贴卡密（一行一张），导入后下单自动预留一张给该订单，卖家在订单里复制发邮件。</p>
 <select id=cp>${prods.map(p=>`<option value=${p.id}>${esc(p.name)}</option>`).join('')}</select>
 <textarea id=codes placeholder='卡密1&#10;卡密2'></textarea><button onclick="importCodes()">导入卡密</button></div>
 <div class=card><h3>设置</h3><label>店铺名</label><input id=shop value="${esc(me.shop)}">
 <label>公告</label><textarea id=notice>${esc(me.notice)}</textarea>
 <label>微信收款码</label><input id=qr type=file accept='image/*'><p class=muted>当前：${esc(me.wechat_qr)||'未上传'}</p>
 <button onclick="saveSettings()">保存设置</button><hr>
 <label>修改卖家密码</label><input id=opw type=password placeholder=当前密码><input id=npw type=password placeholder=新密码>
 <button onclick="changePw()">修改密码</button></div>`}
async function login(){let pw=document.getElementById('pw').value;let r=await api('/api/admin/login','POST',{password:pw,setup:!!window._setup});
 if(r.ok)load();else alert(r.error||'登录失败')}
async function logout(){await api('/api/admin/logout','POST',{});load()}
async function compressImage(file,maxDim=1400,quality=0.85){
 try{
  let bmp;
  if(window.createImageBitmap){bmp=await createImageBitmap(file)}
  else{bmp=await new Promise((res,rej)=>{let img=new Image();img.onload=()=>res(img);img.onerror=rej;img.src=URL.createObjectURL(file)})}
  let w=bmp.width,h=bmp.height;
  if(!w||!h)throw new Error('bad image');
  let scale=Math.min(1,maxDim/Math.max(w,h));
  let canvas=document.createElement('canvas');
  canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
  canvas.getContext('2d').drawImage(bmp,0,0,canvas.width,canvas.height);
  let blob=await new Promise(res=>canvas.toBlob(res,'image/jpeg',quality));
  if(!blob)throw new Error('compress failed');
  return new File([blob],'image.jpg',{type:'image/jpeg'});
 }catch(e){
  if(file.size<=5*1024*1024 && /\.(jpe?g|png|webp|gif)$/i.test(file.name))return file;
  throw new Error('图片处理失败，请换一张 jpg/png 图片，或截图后再上传');
 }
}
async function appendImages(form,inputId){
 for(let x of document.getElementById(inputId).files){form.append('images',await compressImage(x))}
}
async function addProd(){try{let f=new FormData();f.append('name',document.getElementById('n').value);
 f.append('price',document.getElementById('pr').value);f.append('stock',document.getElementById('st').value);
 f.append('description',document.getElementById('d').value);
 await appendImages(f,'imgs');
 let r=await (await fetch('/api/admin/products',{method:'POST',body:f})).json();
 if(r.ok)load();else alert(r.error||'上架失败')}catch(e){alert(e.message||'上架失败，请重试')}}
async function delProd(id){if(!confirm('确定删除该商品吗？'))return;await api('/api/admin/products/'+id,'DELETE');load()}
async function editProd(id){try{let f=new FormData();f.append('name',document.getElementById('en-'+id).value);
 f.append('price',document.getElementById('epr-'+id).value);f.append('stock',document.getElementById('est-'+id).value);
 f.append('description',document.getElementById('ed-'+id).value);
 await appendImages(f,'eimgs-'+id);
 let r=await (await fetch('/api/admin/products/'+id+'/edit',{method:'POST',body:f})).json();
 if(r.ok){alert('已保存');load()}else alert(r.error||'修改失败')}catch(e){alert(e.message||'修改失败，请重试')}}
async function importCodes(){let r=await api('/api/admin/codes','POST',{product_id:+document.getElementById('cp').value,codes:document.getElementById('codes').value});
 alert(r.ok?('导入 '+r.count+' 张'):(r.error||'失败'));if(r.ok)load()}
async function markSent(id){let r=await api('/api/admin/orders/'+id+'/sent','POST',{});if(r.ok)load();else alert(r.error||'失败')}
async function saveSettings(){try{let fd=new FormData();fd.append('shop_name',document.getElementById('shop').value);
 fd.append('notice',document.getElementById('notice').value);
 let q=document.getElementById('qr').files[0];if(q)fd.append('wechat_qr',await compressImage(q,1000,0.92));
 let r=await (await fetch('/api/admin/settings',{method:'POST',body:fd})).json();
 if(r.ok){alert('已保存');load()}else alert(r.error||'失败')}catch(e){alert(e.message||'保存失败，请重试')}}
async function changePw(){let r=await api('/api/admin/password','POST',{old:document.getElementById('opw').value,new:document.getElementById('npw').value});
 alert(r.ok?'密码已修改':(r.error||'失败'));if(r.ok)load()}
load();
</script></body></html>"""

# ---------- 请求处理 ----------
def parse_multipart(handler, boundary):
    length = int(handler.headers.get("Content-Length", 0))
    raw = handler.rfile.read(length)
    parts = []
    for chunk in raw.split(b"--" + boundary):
        if b"\r\n\r\n" not in chunk: continue
        head, body = chunk.split(b"\r\n\r\n", 1)
        if body.endswith(b"\r\n"): body = body[:-2]
        if body.endswith(b"--"): body = body[:-2]
        h = head.decode("utf-8", "ignore")
        name = re.search(r'name="([^"]+)"', h)
        fn = re.search(r'filename="([^"]*)"', h)
        parts.append((name.group(1) if name else "", fn.group(1) if fn else None, body))
    return parts

def save_upload(body, filename):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"): return None
    if len(body) > 8 * 1024 * 1024: return None
    name = secrets.token_hex(8) + ext
    mt, _ = mimetypes.guess_type(name)
    execute("INSERT INTO uploads(name,content_type,data_b64) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET content_type=excluded.content_type, data_b64=excluded.data_b64",
            (name, mt or "application/octet-stream", base64.b64encode(body).decode()))
    return "/uploads/" + name

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200, extra=None):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        if extra:
            for k, v in extra.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def send_html(self, b, code=200, extra=None):
        self.send_response(code); self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        if extra:
            for k, v in extra.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def redirect(self, loc):
        self.send_response(303); self.send_header("Location", loc); self.end_headers()
    def read_json_or_form(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        ct = self.headers.get("Content-Type", "")
        if "application/json" in ct:
            try: return json.loads(raw.decode() or "{}")
            except Exception: return {}
        return {k: v[0] for k, v in parse_qs(raw.decode()).items()}

    def do_GET(self):
        try: self._do_get()
        except Exception as e: self._db_error(e)
    def do_POST(self):
        try: self._do_post()
        except Exception as e: self._db_error(e)
    def do_DELETE(self):
        try: self._do_delete()
        except Exception as e: self._db_error(e)
    def _db_error(self, e):
        print("请求处理失败：", e, flush=True)
        try:
            self.send_json({"ok": False, "error": "服务器或数据库出错，请稍后重试；卖家请检查 Render 环境变量 DATABASE_URL 是否填对"}, 500)
        except Exception:
            pass
    def _do_get(self):
        u = urlparse(self.path); qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/": return self.send_html(storefront())
        if u.path == "/product": return self.send_html(product_page(int(qs.get("id", 0) or 0)))
        if u.path == "/pay": return self.send_html(pay_page(qs.get("order", "")))
        if u.path == "/orders": return self.send_html(orders_page(qs.get("email", "")))
        if u.path == "/admin":
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            b = ADMIN_HTML.encode(); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if u.path.startswith("/uploads/"):
            name = os.path.basename(unquote(u.path))
            row = q1("SELECT content_type, data_b64 FROM uploads WHERE name=?", (name,))
            if row:
                data = base64.b64decode(row["data_b64"])
                self.send_response(200); self.send_header("Content-Type", row["content_type"] or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers(); self.wfile.write(data); return
            p = os.path.join(UPLOADS, name)
            if os.path.isfile(p):
                mt, _ = mimetypes.guess_type(p)
                data = open(p, "rb").read()
                self.send_response(200); self.send_header("Content-Type", mt or "application/octet-stream")
                self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
            return self.send_json({"error": "not found"}, 404)
        if u.path == "/api/admin/me":
            if not get_setting("seller_pw"):
                return self.send_json({"ok": False, "need_setup": True})
            return self.send_json({"ok": authed(self), "shop": get_setting("shop_name"),
                                   "notice": get_setting("notice"), "wechat_qr": get_setting("wechat_qr")})
        if u.path == "/api/admin/export":
            if not authed(self): return self.send_json({"ok": False, "error": "请先登录卖家后台"}, 401)
            data = {"exported_at": int(time.time()),
                    "products": q("SELECT * FROM products ORDER BY id"),
                    "codes": q("SELECT * FROM codes ORDER BY id"),
                    "orders": q("SELECT * FROM orders ORDER BY id"),
                    "uploads": q("SELECT name, content_type, data_b64 FROM uploads ORDER BY name"),
                    "settings": {r["key"]: r["value"] for r in q("SELECT key, value FROM settings WHERE key != 'seller_pw'")}}
            b = json.dumps(data, ensure_ascii=False, indent=2).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=mall-backup.json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if u.path == "/api/admin/products" and authed(self):
            rows = q("SELECT * FROM products ORDER BY id DESC")
            return self.send_json(rows)
        if u.path == "/api/admin/orders" and authed(self):
            rows = q("SELECT * FROM orders ORDER BY id DESC LIMIT 200")
            return self.send_json(rows)
        self.send_json({"error": "not found"}, 404)

    def _do_post(self):
        u = urlparse(self.path)
        if u.path == "/api/order":
            d = self.read_json_or_form()
            email = (d.get("email") or "").strip()
            if not EMAIL_RE.match(email): return self.send_html(page("邮箱格式不对", "<p>邮箱格式不对，请返回重新填写。</p>"), 400)
            try: pid = int(d.get("product_id") or 0)
            except ValueError: return self.send_html(page("商品不存在", "<p>商品不存在。</p>"), 400)
            with LOCK:
                p = q1("SELECT * FROM products WHERE id=?", (pid,))
                if not p: return self.send_html(page("商品不存在", "<p>商品不存在。</p>"), 400)
                if p["stock"] <= 0: return self.send_html(page("库存不足", "<p>该商品库存不足，请联系卖家。</p>"), 400)
                ono = time.strftime("%Y%m%d%H%M%S") + secrets.token_hex(3)
                code_row = q1("SELECT * FROM codes WHERE product_id=? AND used=0 ORDER BY id LIMIT 1", (pid,))
                code = code_row["code"] if code_row else ""
                oid = insert_id("INSERT INTO orders(order_no,product_id,product_name,price_cents,email,status,code,created_at) VALUES(?,?,?,?,?,?,?,?)",
                                (ono, pid, p["name"], p["price_cents"], email, "待付款", code, int(time.time())))
                if code_row: execute("UPDATE codes SET used=1, order_id=? WHERE id=?", (oid, code_row["id"]))
                execute("UPDATE products SET stock=stock-1 WHERE id=?", (pid,))
            return self.redirect("/pay?order=" + ono)
        if u.path == "/api/paid":
            d = self.read_json_or_form()
            email = ""
            r = q1("SELECT email FROM orders WHERE order_no=?", (d.get("order_no", ""),))
            if r: email = r["email"]
            execute("UPDATE orders SET status='已付款，待发卡密' WHERE order_no=?", (d.get("order_no", ""),))
            return self.redirect("/orders?email=" + email)
        if u.path == "/api/admin/login":
            d = self.read_json_or_form(); pw = d.get("password") or ""
            if len(pw) < 4: return self.send_json({"ok": False, "error": "密码至少 4 位"}, 400)
            if not get_setting("seller_pw"):
                set_setting("seller_pw", hash_pw(pw))
                return self.send_json({"ok": True}, extra={"Set-Cookie": f"session={new_session()}; Path=/; HttpOnly"})
            if check_pw(pw, get_setting("seller_pw")):
                return self.send_json({"ok": True}, extra={"Set-Cookie": f"session={new_session()}; Path=/; HttpOnly"})
            return self.send_json({"ok": False, "error": "密码不对"}, 401)
        if u.path == "/api/admin/logout":
            return self.send_json({"ok": True}, extra={"Set-Cookie": "session=; Path=/; Max-Age=0"})
        if not authed(self): return self.send_json({"ok": False, "error": "请先登录卖家后台"}, 401)
        if u.path == "/api/admin/codes":
            d = self.read_json_or_form()
            lines = [x.strip() for x in str(d.get("codes", "")).splitlines() if x.strip()]
            if not lines: return self.send_json({"ok": False, "error": "没有可导入的卡密"}, 400)
            for x in lines:
                execute("INSERT INTO codes(product_id,code) VALUES(?,?)", (int(d["product_id"]), x))
            return self.send_json({"ok": True, "count": len(lines)})
        if u.path == "/api/admin/password":
            d = self.read_json_or_form()
            if not check_pw(d.get("old", ""), get_setting("seller_pw")):
                return self.send_json({"ok": False, "error": "当前密码不对"}, 401)
            if len(d.get("new", "")) < 4: return self.send_json({"ok": False, "error": "新密码至少 4 位"}, 400)
            set_setting("seller_pw", hash_pw(d["new"]))
            return self.send_json({"ok": True})
        if u.path == "/api/admin/settings":
            ct = self.headers.get("Content-Type", "")
            if "multipart/form-data" in ct:
                bnd = ct.split("boundary=")[1].encode()
                vals = {}
                for name, fn, body in parse_multipart(self, bnd):
                    if fn: vals[name] = save_upload(body, fn)
                    else: vals[name] = body.decode()
                if vals.get("shop_name"): set_setting("shop_name", vals["shop_name"])
                if "notice" in vals: set_setting("notice", vals["notice"])
                if vals.get("wechat_qr"): set_setting("wechat_qr", vals["wechat_qr"])
                return self.send_json({"ok": True})
            return self.send_json({"ok": False, "error": "需要表单上传"}, 400)
        if u.path == "/api/admin/products":
            ct = self.headers.get("Content-Type", "")
            if "multipart/form-data" not in ct: return self.send_json({"ok": False, "error": "需要表单上传"}, 400)
            bnd = ct.split("boundary=")[1].encode()
            vals = {}; imgs = []
            for name, fn, body in parse_multipart(self, bnd):
                if name == "images" and fn:
                    u2 = save_upload(body, fn)
                    if u2: imgs.append(u2)
                elif not fn: vals[name] = body.decode()
            try: price = int(round(float(vals.get("price", 0)) * 100)); stock = int(vals.get("stock", 0))
            except ValueError: return self.send_json({"ok": False, "error": "价格或库存格式不对"}, 400)
            if not vals.get("name"): return self.send_json({"ok": False, "error": "请填商品名"}, 400)
            insert_id("INSERT INTO products(name,price_cents,stock,description,images,created_at) VALUES(?,?,?,?,?,?)",
                      (vals["name"], price, stock, vals.get("description", ""), json.dumps(imgs, ensure_ascii=False), int(time.time())))
            return self.send_json({"ok": True})
        m = re.match(r"^/api/admin/products/(\d+)/edit$", u.path)
        if m:
            pid = int(m.group(1))
            ct = self.headers.get("Content-Type", "")
            if "multipart/form-data" not in ct: return self.send_json({"ok": False, "error": "需要表单上传"}, 400)
            bnd = ct.split("boundary=")[1].encode()
            vals = {}; imgs = []
            for name, fn, body in parse_multipart(self, bnd):
                if name == "images" and fn:
                    u2 = save_upload(body, fn)
                    if u2: imgs.append(u2)
                elif not fn: vals[name] = body.decode()
            try: price = int(round(float(vals.get("price", 0)) * 100)); stock = int(vals.get("stock", 0))
            except ValueError: return self.send_json({"ok": False, "error": "价格或库存格式不对"}, 400)
            if not vals.get("name"): return self.send_json({"ok": False, "error": "请填商品名"}, 400)
            row = q1("SELECT images FROM products WHERE id=?", (pid,))
            if not row: return self.send_json({"ok": False, "error": "商品不存在"}, 404)
            new_images = json.dumps(imgs, ensure_ascii=False) if imgs else row["images"]
            execute("UPDATE products SET name=?, price_cents=?, stock=?, description=?, images=? WHERE id=?",
                    (vals["name"], price, stock, vals.get("description", ""), new_images, pid))
            return self.send_json({"ok": True})
        m = re.match(r"^/api/admin/orders/(\d+)/sent$", u.path)
        if m:
            execute("UPDATE orders SET status='已发卡密', sent_at=? WHERE id=?", (int(time.time()), int(m.group(1))))
            return self.send_json({"ok": True})
        self.send_json({"error": "not found"}, 404)

    def _do_delete(self):
        if not authed(self): return self.send_json({"ok": False, "error": "请先登录"}, 401)
        m = re.match(r"^/api/admin/products/(\d+)$", urlparse(self.path).path)
        if m:
            execute("DELETE FROM products WHERE id=?", (int(m.group(1)),))
            return self.send_json({"ok": True})
        self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    try:
        init_db()
        print("数据库：", "Neon Postgres（DATABASE_URL）" if USE_PG else f"本地 SQLite（{DB}）")
    except Exception as e:
        print("数据库初始化失败，服务仍启动，修好 DATABASE_URL 后刷新即可：", e)
    print(f"虚拟商品商城已启动：http://0.0.0.0:{PORT}/  管理后台：http://0.0.0.0:{PORT}/admin")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
