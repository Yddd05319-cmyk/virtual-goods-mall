# 虚拟商品商城 · Render 免费部署说明

## 准备
1. 注册 Render：https://render.com ，只用邮箱就能注册，不用信用卡。
2. 把这个文件夹里的 server.py 传到 GitHub（新建一个仓库，只放 server.py 和 render.yaml 即可），或者在 Render 里选 "Deploy from GitHub"。
   没有 GitHub 也可以在 Render 控制台用 "New Web Service" → 选你的仓库。

## 在 Render 上部署
1. Render → New → Web Service → 选你的仓库
2. Name：virtual-goods-mall
3. Environment：Python
4. Build Command：`echo ok`（界面不让留空时填这个）
5. Start Command：`python3 server.py`
6. Plan：选 Free
7. 点 Create Web Service，等部署完成，Render 会给你一个公开链接，形如 https://virtual-goods-mall.onrender.com

## 数据持久化（Neon，免费，必做）
Render 免费档没有持久磁盘，休眠/重启/重新部署会清空本地数据，所以商品、订单、卡密、图片、收款码要存到 Neon 的免费 Postgres：
1. 打开 https://neon.com ，用 GitHub 注册，不用绑卡。
2. 新建一个 Project，区域选离 Render 近的（Render 在 Oregon 就选 US West 一带，没有就默认）。
3. 在 Neon 控制台复制连接串（Connection string，形如 `postgresql://用户:密码@ep-xxx...neon.tech/neondb?sslmode=require`）。
4. 回 Render → 你的 Web Service → Environment → Add Environment Variable：Key 填 `DATABASE_URL`，Value 粘贴连接串，保存。Render 会自动重新部署。
5. 连接串相当于数据库密码，不要发到聊天或公开地方，只填在 Render 环境变量里。
没填 DATABASE_URL 时程序会用本地 SQLite，只适合本地测试，数据重启就没。

## 部署后
1. 打开 `https://你的链接/admin`，第一次设置卖家密码
2. 在后台上传微信收款码、上架第一件商品、导入卡密
3. 买家链接就是 Render 给你的那个链接，发给买家就能用

## 注意（免费档的限制）
- Render 免费档长时间没人访问会休眠，第一次打开要等几十秒才醒，之后就正常了。
- 数据存在 Neon 后，Render 休眠/重启/重新部署不会丢商品、订单、卡密和图片。备份还是建议定期在后台点“下载备份”存一份，正式卖货前先上架测试商品试一单。
- 微信收款码印的是 ¥25.00，卖不是 ¥25 的商品前，先在后台换一张对应金额的码。
- API 还没接：gemini666.com 无文档，苏哲代理 API 你已决定先不评估，继续手动发货。
