# 年年 QQ Bot

「年年 QQ Bot」，是我和小缘一点一点做出来的。

她可以聊天，也有一些可以慢慢玩下去的内容。现在有聊天、记忆、心情和好感度，也在加生活养成、经济交易和战斗探索。

现在大概有这些：

- 聊天与陪伴：AI 对话、图片理解（需要大模型支持）、上下文与记忆、心情、睡眠、日记和生日互动。
- 日常玩法：签到、任务、打工、投喂、贴贴、运势、成就和称号。
- 生活养成：钓鱼、种植、农场、烹饪、家园、梦境温室和宠物生活。
- 经济与收集：银行、借还款、投资、商店、玩家交易、扭蛋、祈愿和合成。
- 探索与战斗：裂隙探索、怪物图鉴、装备养成、裂隙牧场、世界首领。
- 群管理：公告、反馈、指令查询、回复频率控制和维护工具等等。

项目基于 Python、NoneBot2 和 OneBot V11，数据用 SQLite。很多玩法还在调整、修正，不保证每个功能都验收完了哦！

## 版本与开发时间

Git 里最早的提交是 2025 年 6 月 19 日，到 2026 年 10 月 18 日是 486 天，一年四个月。这个时间从第一条现存提交算起，中间也不是天天都在更新，不过想想，真是过去了很久啊。

目前仍在开发中，暂未统一编号。

## 本地运行

使用 Python 3.10 或更新版本，在项目目录创建虚拟环境并安装依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

填写 `.env` 中的账号、群组和模型配置，再启动：

```powershell
.\.venv\Scripts\python bot.py
```

OneBot V11 客户端需要单独安装，将反向 WebSocket 地址指向 `ws://127.0.0.1:8080/onebot/v11/ws`。

从项目目录启动，玩家数据保存在 `userdata_v5.db`。

代码检索是可选功能。需要时安装 `requirements-search.txt`，再运行 `python -m common.code_indexer` 建立本地索引。

## 贡献者

- Lunevie 与小缘
- ChatGPT、Codex 与 Gemini：协助开发与维护。

## 使用许可

年年 QQ Bot 欢迎个人学习、非商业部署、修改及二次开发。

若您重新发布本项目或基于本项目修改后的版本，请保留原有版权及许可证声明，并在显著位置明确标注原作者和原项目地址。

- 原作者：Lunevie 与小缘
- 原项目：[https://github.com/Lunevie-Yueqi/Niannian-QQ-Bot](https://github.com/Lunevie-Yueqi/Niannian-QQ-Bot)

本项目禁止商业使用，包括但不限于付费部署服务、收费运营、出售源码、出售修改版本及利用本项目提供营利性服务。

详细授权条款见 [LICENSE](LICENSE) 文件。

感谢您对原创开发者及其劳动成果的尊重。
