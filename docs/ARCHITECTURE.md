# 系统架构与验证边界

## BTC 研究模块（本地版本）

| 数据来源 | 处理对象 | 用途 |
| --- | --- | --- |
| BGeometrics | 链上成本、筹码分布和盈亏 | 观察持有者的潜在交易动机 |
| Coin Metrics、Coinbase | 交易所 BTC 流向与美元价格参考 | 对照筹码变化和市场价格 |
| Binance | BTCUSDT 永续合约盘口和主动成交 | 观察挂单变化、成交方向和价格冲击 |

各来源保留独立标识。采集模块校验数据后分别保存原始记录和研究变量，网页从本地读取结果，支持历史查询与图表对照。

筹码分析展示成本分布、盈亏状态与交易所流向。订单流分析展示成交活动和动态流动性。链上转移与合约成交无法直接对应到同一批持有者。

研究界面标明数据缺失。上述变量仅用于研究展示，不自动触发交易。

## 数据和执行边界

`crypto_data/layer.py` 将 Binance 公开数据写入本地 SQLite，`crypto_data/research.py` 提供研究指标。`crypto_data/freqtrade_adapter.py` 读取本机 Freqtrade REST 状态及 Feather 历史 K 线；`freqtrade_download.py` 调用外部 CLI 下载。交易所、现货/永续、交易对、周期、UTC 时间与来源在适配层分别标识。Binance 和 OKX 数据不拼接。

`crypto_data/dashboard.py` 提供本地网页和任务接口。`strategy_manager.py` 将 SMA001、CB001、SR001 的自研模拟结果与 Freqtrade 回测结果并列展示，保留原始输出。

`hyperopt_manager.py` 支持 SMA001、CB001 和 SR001 的参数优化。它调用 Freqtrade Hyperopt 进行样本内搜索，生成候选参数排名和参数敏感性摘要。自研引擎和 Freqtrade 使用排名第一的同一组参数，在随后的独立样本外区间分别回测。候选参数保存在本地忽略目录，不修改策略默认值。

Freqtrade 是外部进程和数据目录。当前 CLI 适配按 `<freqtrade-root>/user_data/data/okx` 定位根目录，并查找根目录下的 `.venv/bin/freqtrade` 与 `config.json`；其他布局尚未验证。仓库内 `ft_strategies/` 是本项目编写的适配策略；没有复制 Freqtrade 官方源码。Python 运行依赖见 `requirements.txt`，Freqtrade 需按其官方文档单独安装。

## 策略与回测

- SMA001：默认短/长均线为 5/50 根，偏离阈值 0.1%，连续确认 3 根。
- CB001：默认入场/退出通道为先前 20/10 根 5 分钟 K 线，突破幅度 0.1%。
- SR001：默认 5 分钟 K 线、60 根回看、左右各 3 根已完成 K 线确认极值，突破幅度 0.1%。

自研模拟器和 Freqtrade 使用不同撮合及资金规则。固定滑点、钱包约束、区间末强制平仓、交易所精度和夏普率口径不能完全统一；界面展示差异，不调整任一引擎原始结果。任务串行执行以控制内存占用。

三种策略均已完成参数优化和样本外双引擎回测的小规模功能验证。该验证仅确认流程可以运行，不能据此判断参数的稳健性或策略的盈利能力。

## 上游与许可证

数据处理模块参考 FinRL-Trading 的 `src/data/data_processor.py`，沿用部分指标公式、数据存储思路及 `get_price_data` 命名；本仓库保留 Apache-2.0 文本及适配来源说明。`LICENSE-chanGy` 是项目中已有的 MIT 许可声明。Freqtrade 官方项目声明 GPL-3.0-only；本仓库通过其公开接口调用单独安装的程序，未纳入其源码。正式发布前需再次确认仓库自身代码的许可归属及所需声明。
