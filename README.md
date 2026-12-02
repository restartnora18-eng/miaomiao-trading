# 喵喵交易

喵喵交易是本地运行的加密市场研究与策略回测工具。网页作为统一操作界面；Binance 数据层和自研回测引擎保留，Freqtrade 通过独立适配层提供 OKX 历史数据管理、回测和三种基础策略的参数优化。两种数据来源分别标识和存储，不自动合并。本项目不包含实盘交易执行入口。

## 架构与功能

```text
本地网页（crypto_data/web）
  ├─ Binance 公开市场数据 → SQLite → 研究与自研回测
  └─ Freqtrade 适配层 → 本地 REST API / CLI / Feather 数据
                         ├─ 异步历史下载与覆盖检查
                         ├─ 自研 / Freqtrade 双引擎回测
                         └─ 三策略 Hyperopt → 独立样本外验证
```

- 基础策略：SMA001 双均线、CB001 通道突破、SR001 已确认支撑阻力。信号按已完成 K 线计算，回测模拟下一根开盘成交。
- 回测：单策略、单币种异步任务；显示两引擎原始结果、统一口径指标及逐笔差异。两引擎的滑点、期末平仓、钱包约束等规则仍存在差异。
- 参数优化：SMA001 搜索均线、偏离阈值和确认根数，CB001 搜索入场与退出通道长度，SR001 搜索回看长度与突破幅度。样本内搜索与样本外验证分离；候选参数不会自动覆盖原策略默认值。
- 数据管理：Binance 原有数据独立保存；Freqtrade 读取 OKX 现货 Feather 文件，支持下载、增量补齐及覆盖检查。

技术栈：Python、pandas、pyarrow、SQLite、原生 HTML/CSS/JavaScript；Freqtrade 是单独安装的外部引擎，不随本仓库分发。

## 安装与启动

核心数据层需要 Python 3.10+；Freqtrade 的 Python 版本要求以其官方文档为准。在项目目录执行：

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m crypto_data.dashboard --dir data
```

网页仅绑定本机。未配置 Freqtrade 时，Binance 数据层及原有回测入口仍可使用。要使用 Freqtrade 模块，需另行安装并配置 Freqtrade，再将 [`freqtrade.example.json`](freqtrade.example.json) 复制为 Git 忽略的 `freqtrade.local.json`，填写本机 API 地址、历史数据目录及认证信息；也可使用 `MIAOMIAO_FREQTRADE_*` 环境变量。当前 CLI 适配要求 Freqtrade 根目录含 `.venv/bin/freqtrade` 和 `config.json`，历史目录采用 `user_data/data/okx` 布局；其他安装布局尚未验证。请勿提交本地配置、数据库或任务结果。

运行测试：

```sh
python -m unittest -q
```

## 当前进度与限制

已验证四币种的基础研究与回测流程、三条策略的双引擎适配。三种策略均已通过单 worker、5 轮搜索和独立样本外双引擎回测。CB001、SR001 的验证使用 7 天样本内和随后 3 天样本外数据。相关测试 12 项通过。Dry-run 模块已通过独立进程和本机接口的受控验收。正式 8769 服务迁移尚未完成，当前仍由旧工作区提供服务。详见[开发进度](DEVELOPMENT_PROGRESS.md)。资源限制和引擎差异见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)，安全的开发摘要见 [`docs/CHANGELOG.md`](docs/CHANGELOG.md)。

## 许可证与上游

本仓库的 `LICENSE` 保存 Apache-2.0 许可文本，`LICENSE-chanGy` 保存既有 MIT 许可声明；原有数据处理适配来源及许可证关系见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。Freqtrade 官方项目采用 GPL-3.0-only；本仓库仅包含独立编写的策略适配代码和调用接口，不复制其官方源码。使用或再分发时仍需遵守各上游项目的许可条款。
