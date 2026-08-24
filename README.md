# 电影放票监控

本程序每 5 分钟读取两家猫眼影院页面，监控《奥德赛》的 IMAX 可购场次，并通过钉钉自定义机器人通知。

目前同时监控：

- 寰映影城（大融城激光IMAX店）；
- MOViE MOViE 影城（前滩太古里店）。

## 首次配置

在当前目录打开 PowerShell，运行配置向导：

```powershell
$python = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
& $python setup_config.py
```

按提示填写：

- `dingtalk_webhook`：钉钉机器人的 Webhook；
- `dingtalk_secret`：钉钉“加签”密钥。

密钥输入时不会显示。不要把 `config.json` 发给别人，也不要提交到公开仓库。

## 运行

```powershell
& $python watcher.py --once
```

第一次运行只建立基线，不会发送已有场次。确认检测正常后，启动持续监控：

```powershell
& $python watcher.py
```

按 `Ctrl+C` 停止。

测试钉钉机器人：

```powershell
& $python watcher.py --test-notification
```

如果猫眼页面出现验证或需要人工查看，可暂时显示浏览器窗口：

```powershell
& $python watcher.py --once --visible
```

## 部署到 GitHub Actions（电脑和 NAS 可关闭）

项目内已经附带 `.github/workflows/movie-watcher.yml`。它会按每 5 分钟运行一次，首次运行建立基线，后续只在发现新的“可购买 IMAX 场次”时发送钉钉消息。

操作步骤：

1. 在 GitHub 新建一个仓库。把本文件夹里的内容上传到仓库根目录，确保仓库根目录直接包含 `watcher.py` 和 `.github` 文件夹。
2. 在仓库的 `Settings` → `Secrets and variables` → `Actions` 中新增两个 Repository secret：
   - `DINGTALK_WEBHOOK`：钉钉机器人的 Webhook；
   - `DINGTALK_SECRET`：钉钉机器人的加签密钥。
3. 打开仓库的 `Actions`，选择 `Movie ticket watcher`，点击 `Run workflow` 手动运行一次。
4. 第一次运行只建立当前场次基线，不会把已有场次当成新放票。之后由 GitHub 定时运行。

不要上传本地的 `config.json` 和 `state.json`，它们已经被 `.gitignore` 排除；尤其不要把 Webhook 或加签密钥写进代码。GitHub Actions 会通过 Secrets 注入密钥，并通过缓存保留上一次检测状态。

GitHub 的定时任务可能会有几分钟延迟；如果仓库很久没有活动，建议偶尔打开 Actions 页面确认工作流仍处于启用状态。

## 当前规则

- 影院：寰映影城（大融城激光IMAX店）；
- 影院：MOViE MOViE 影城（前滩太古里店）；
- 电影：《奥德赛》；
- 影厅/版本：包含 `IMAX`；
- 只记录带有“选座购票”链接的场次；
- 只通知之前没有记录过的新场次；
- 程序只检测和通知，不自动购票。
