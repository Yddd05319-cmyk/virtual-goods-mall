# 虚拟商品商城 · Render 免费部署说明

## 准备
1. 注册 Render：https://render.com ，只用邮箱就能注册，不用信用卡。
2. 把这个文件夹里的 server.py 传到 GitHub（新建一个仓库，只放 server.py 和 render.yaml 即可），或者在 Render 里选 "Deploy from GitHub"。
   没有 GitHub 也可以在 Render 控制台用 "New Web Service" → 选你的仓库。

## 在 Render 上部署
1. Render → New → Web Service → 选你的仓库
2. Name：virtual-goods-mall
3. Environment：Python
4. Build Command：留空
5. Start Command：`python3 server.py`
6. Plan：选 Free
7. 点 Create Web Service，等部署完成，Render 会给你一个公开链接，形如 https://virtual-goods-mall.onrender.com

## 部署后
1. 打开 `https://你的链接/admin`，第一次设置卖家密码
2. 在后台上传微信收款码、上架第一件商品、导入卡密
3. 买家链接就是 Render 给你的那个链接，发给买家就能用

## 注意（免费档的限制）
- Render 免费档长时间没人访问会休眠，第一次打开要等几十秒才醒，之后就正常了。
- 免费档没有持久磁盘，服务器重启 / 重新部署后，商品、订单、卡密数据可能会丢。重要数据定期在后台截图 / 导出备份，正式卖货前先在后台上架测试商品试一单。
- 微信收款码印的是 ¥25.00，卖不是 ¥25 的商品前，先在后台换一张对应金额的码。
- API 还没接：gemini666.com 无文档，苏哲代理 API 你已决定先不评估，继续手动发货。
