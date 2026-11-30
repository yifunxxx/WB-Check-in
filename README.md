# WB-Check-in

WorkBuddy 签到与成长任务自动化管理服务，整合：
- **脚本引擎**：[`L0NE-6/WorkBuddy-Daily`](https://github.com/L0NE-6/WorkBuddy-Daily)（国内版全流程签到 / 23 项成长任务 / 小程序链式任务 / 8 项互动玩法 / 国际版每日活跃 / Token 永续 / 多渠道推送）
- **管理面板 UI**：适配自 [`linguo2625469/workbuddy2api-panel`](https://github.com/linguo2625469/workbuddy2api-panel)（冷石墨明暗双主题 + 移动端响应式单页控制台）

> 本项目仅限个人自用账号管理，禁止用于批量注册、商业售卖或对外分发。内置脚本保留原作者声明，详见 [scripts/NOTICE.md](scripts/NOTICE.md) 与 [scripts/LICENSE](scripts/LICENSE)。

---

## 核心特性

- **双区账号管理**：支持国内版（`CN`）与国际版（`INTL`）账号统一管理，内置 **国内微信/QQ 扫码 OAuth 授权**、**国内短信验证码登录**、**国际版 OAuth 设备授权** 以及混合格式批量导入（自动拦截 5.6.2+ `$wbEncrypted` 加密信封）。
- **Token 永续闭环**：脚本续期后自动将新 AT/RT 同步回 `/data/accounts.json`，容器重启不丢失。
- **任务中心**：支持全账号待办扫描、并发队列执行（1~3 并发）、子任务白/黑名单与常用预设（带热力墙提醒）、国内补签巡检（`--sign-retry-only`）。
- **双口径积分构成**：区分「月度套餐（月底清零）」与「活动赠送（30 天逐笔到期）」，支持自定义预警天数与积分变动历史。
- **热更新定时排程**：内置 4 组独立 Cron（国内日常、夜猫子窗口、国际版日常、积分快照刷新），面板修改保存即生效。
- **6 渠道消息推送**：支持 PushPlus / Bark / WxPusher / Server酱 / 企业微信 / 钉钉及一键测试推送。
- **实时分频道日志**：按「签到 / 任务 / 推送 / 系统」筛选与关键词检索。

---

## Docker 部署指南

镜像已自动构建并发布至 Docker Hub：**`yifunxxx/wb-check-in:latest`**（支持 `linux/amd64` 和 `linux/arm64` 双架构，随上游脚本自动同步更新）。

### 方式一：直接拉取 Docker Hub 镜像运行（推荐，无需拉代码）

#### 1. 单条命令启动
```bash
docker run -d \
  --name wb-check-in \
  --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -e PANEL_PASSWORD=your_strong_password \
  -v $(pwd)/data:/data \
  yifunxxx/wb-check-in:latest
```

#### 2. 或使用精简 `docker-compose.yml`
在服务器新建目录并创建 `docker-compose.yml`：

```yaml
services:
  wb-check-in:
    image: yifunxxx/wb-check-in:latest
    container_name: wb-check-in
    restart: unless-stopped
    ports:
      - "8080:8080"             # 宿主机端口:容器端口，可改成其他端口如 18080:8080
    environment:
      - TZ=Asia/Shanghai
      - DATA_DIR=/data
      - PANEL_PASSWORD=your_strong_password   # 留空则不鉴权，也可启动后在面板中修改
    volumes:
      - ./data:/data            # 持久化账号、配置、Token 状态和日志
```

启动与更新：
```bash
# 启动服务
docker compose up -d

# 后续拉取最新镜像并平滑升级（./data 数据完全保留）
docker compose pull && docker compose up -d
```

启动后访问：`http://服务器IP:8080`（健康检查接口：`http://服务器IP:8080/healthz`）。

---

### 方式二：从源码本地构建部署

如果你希望自行修改源码或离线构建镜像：

```bash
git clone https://github.com/yifunxxx/WB-Check-in.git
cd WB-Check-in
docker compose up -d --build
```

#### 常用运维命令
```bash
# 查看运行日志
docker compose logs -f

# 重启服务
docker compose restart

# 停止并移除容器（./data 中的数据会保留）
docker compose down

# 源码方式更新
git pull && docker compose up -d --build
```

---

### 环境变量说明

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `PORT` | `8080` | 容器内服务监听端口 |
| `DATA_DIR` | `/data` | 持久化数据目录 |
| `PANEL_PASSWORD` | 空 | 面板访问密码（留空则匿名访问；面板中保存密码后会覆盖此默认值） |
| `TZ` | `Asia/Shanghai` | 容器与定时调度时区 |

---

### 数据持久化与备份

所有持久化数据均位于宿主机挂载目录 `./data` 中，升级或重建容器不会丢失数据：

```text
data/
├── accounts.json          # 账号列表、Token 凭据与积分/签到快照
├── config.json            # 定时排程、任务过滤、推送渠道与面板密码
├── credits_history.json   # 积分变动历史记录
├── state/                 # 脚本状态目录（Token 续期库、补签/补偿防重状态）
└── logs/                  # 按日期归档的运行日志（YYYY-MM-DD.log）
```

> 备份时直接打包 `./data` 目录即可；注意 `accounts.json` 与 `state/` 中包含账号凭据，请勿公开分享或提交到代码仓库。

---

## 首次使用快速上手

1. 浏览器打开 `http://服务器IP:8080`（如设置了 `PANEL_PASSWORD`，输入密码进入）。
2. 点击右上角 **「添加账号」**：
   - **国内扫码授权**：点击生成链接，用微信 / QQ 扫码确认即可自动入库；
   - **国内短信登录**：输入手机号获取验证码登录，直接拿到明文 AT/RT；
   - **国际 OAuth 授权**：点击生成链接，使用 Google / GitHub / X 授权；
   - **批量导入 Token**：每行粘贴一条 `手机号:AT:RT`（国内）或 `备注|AT|uid|RT`（国际）。
3. 进入左侧 **「定时与配置」**：按需调整 4 组 Cron 排程、任务白/黑名单（如防止积分集中过期可设为 `checkin,travel,chat_5`）和推送通知渠道，点击保存立即生效。

---

## 本地开发与测试

```bash
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8080 --reload
```

运行自动化测试：

```bash
python -m pytest tests/ -v
```

---

## 升级上游脚本

- **自动同步（已内置）**：仓库配置了 [`.github/workflows/sync-upstream.yml`](.github/workflows/sync-upstream.yml)，每天北京时间 `02:30` 自动检测 `L0NE-6/WorkBuddy-Daily` 更新，测试通过后自动提交到 `master`、打版本标签并触发构建推送最新 Docker Hub 镜像；服务器端只需 `docker compose pull && docker compose up -d` 即可完成升级。
- **手动覆盖**：也可以直接将新版 `workbuddy_daily.py`、`workbuddy_intl_daily.py`、`workbuddy_login.py`、`workbuddy_intl_login.py`、`credits_report.py` 覆盖至 `scripts/` 目录后重新构建镜像。
