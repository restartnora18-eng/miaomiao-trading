# 喵喵交易

独立的 Python 数据层。使用 Binance 公开行情数据，标的为 BTCUSDT、ETHUSDT、XRPUSDT 和 LTCUSDT。数据按现货（`spot`）与 USDⓈ-M 永续（`perp`）区分。

## 安装与调用

在本目录下使用 Python 3.10 或以上版本。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m crypto_data history BTCUSDT --interval 1h --start 2026-11-22 --end 2026-11-23
python -m crypto_data history ETHUSDT --market perp --interval 1h --start 2026-11-22 --end 2026-11-23
python -m crypto_data funding ETHUSDT --market perp --start 2026-11-22 --end 2026-11-23
python -m crypto_data live BTCUSDT --interval 1m --poll 15
python -m unittest -v
```

`live` 默认采样一次。设置 `--poll` 后，按秒轮询最新成交价及最近一根已收盘 K 线，永续还采样标记价、指数价、最新资金费率和未平仓量。可以用 `--dir` 设置数据目录。

```python
from crypto_data import DataStore

store = DataStore("data")
bars = store.get_price_data(
    ["BTCUSDT", "ETHUSDT"], "2026-11-22", "2026-11-23",
    market="spot", interval="1h",
)
funding = store.read("ETHUSDT", "perp", kind="funding")
```

历史查询范围为左闭右开区间，未附时区的输入按 UTC 解释。K 线按周期对齐，包含周末和节假日，返回的 `time` 为开盘时间，`available_at` 为该 K 线完成时间。消费者做时点查询时以 `available_at` 为准。`read` 也可读取已保存的实时快照。支持 1m、5m、15m、1h、4h、1d。

原始 API 响应和请求参数保存在 `data/raw/` 的 JSON。处理后的记录存入 `data/processed/market.sqlite3`，由市场、标的、数据类型、周期和时间共同确定唯一键。历史同步返回缺口、重复、异常及冲突统计。价格和成交量检查包含非有限数值、价格区间矛盾、负成交量和时间边界错误。冲突保留首次有效记录，原始响应可用于复核。指标遇到断档重新预热，补齐数据后会重新计算，避免跨缺口计算收益。

## 上游及适配

上游 FinRL-Trading 固定提交为 `4409abe925c904e570be78ebfb5e77ac3491dff8`。随项目包含上游 Apache-2.0 许可证。上游 `src/data/` 及完整依赖清单可在单独的官方浅克隆中检查。

| 范围 | 实现 |
| --- | --- |
| 上游复用 | 从 `src/data/data_processor.py` 适配收益率、SMA、RSI、MACD、滚动波动率公式。沿用 `DataStore.get_price_data` 命名和原始／处理存储思路。 |
| 处理适配 | BTC、ETH 直接使用成交价格，相当于复权因子 1。按市场、标的和连续 K 线段计算，窗口单位由“日”改为“根”。RSI 与 MACD 直接按各序列计算并对齐到每根 K 线。 |
| 新增 | Binance REST 分页及轮询、UTC 全天候网格、衍生品采集、原始响应归档、SQLite 幂等写入、异常统计及 CLI。 |
| 依赖 | 运行时直接依赖 pandas。网络、SQLite 与测试使用 Python 标准库。QuantConnect、FMP、Yahoo Finance、NYSE 日历及上游股票基本面处理均不需要。 |

[官方源码](https://github.com/AI4Finance-Foundation/FinRL-Trading/tree/4409abe925c904e570be78ebfb5e77ac3491dff8/src/data) · [Binance 现货 API](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/rest-api/market) · [Binance 永续 API](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)

## 验证与范围

- 本地测试覆盖跨页同步、周末和 UTC、重复和冲突、无效 OHLC、缺口及补齐重算、标的限制与衍生品转换。
- 直连 Binance 现货通过。BTCUSDT 和 ETHUSDT 各获取 24 根小时 K 线，缺失、异常及重复均为 0，两者的当前报价均能写入并读取。
- 当前网络访问 Binance 永续 API 返回 HTTP 451。永续 K 线、资金费率、报价、标记价和未平仓量在本地模拟测试中通过，实际 API 接入尚未联机验证。
- 当前实时能力为 REST 轮询。WebSocket、历史未平仓量、资金费率事件完整性判定、统计型价格异常识别和大规模历史数据的增量指标计算尚未实现。K 线缺口可通过补拉指定区间处理。项目范围仅为数据层。

## 本地行情网页

在项目目录启动网页，终端会打印本地地址。页面和 Python 调用使用同一个 SQLite 数据文件。

```sh
python -m crypto_data.dashboard
```

默认地址为 `http://127.0.0.1:8765/`。页面支持 BTC / ETH / XRP / LTC、现货 / USDT 永续和 K 线周期切换，显示收盘趋势、报价、最近 K 线和可用的衍生品数据。初始现货样本来自项目联机测试，页面标出样本时点。点击「从 Binance 更新」会同步所选组合的最近 120 根已收盘 K 线及最新快照，并显示数据质量统计。永续联机结果取决于当前网络能否访问 Binance 永续 API。

## 市场研究工作区

启动 `python -m crypto_data.dashboard` 后，打开「市场研究」。按标的及数据分类筛选，点选指标可查看历史曲线和最近记录。盘口页面同时列出买卖挂单和价差。网页支持手动更新及页面打开时的每分钟轮询。

可在网页关闭时通过 `python -m crypto_data.research BTC` 和 `python -m crypto_data.research ETH` 同步单个标的。XRP 和 LTC 使用相同命令，替换标的即可。读取接口与现有 `DataStore` 共用数据库，原始响应存于 `data/raw/research/`，规范化记录与最近更新状态分别存入 `research`、`research_status` 表。

```python
from crypto_data.research import ResearchStore

store = ResearchStore("data")
print(store.catalog("BTC"))
print(store.read_series("ETH", "gate_basis", start="2026-11-25T00:00:00Z", limit=168))
```

`read_series` 返回按 UTC 时间排序的记录，左右范围分别为包含和排除，记录包含 `time`、`event`、`value` 和指标专属字段。HTTP 入口为 `GET /api/catalog`、`GET /api/series` 和 `POST /api/research-refresh`。原有 K 线读取、同步和特征计算接口仍可使用。数据供应及测试详情见 [接入清单](DATA_COVERAGE.md)。

对于后续获得授权的 CoinGlass 账户，`crypto_data.research.coinglass_get(endpoint, params)` 可读取服务端环境变量 `COINGLASS_API_KEY` 调用官方 API。当前同步流程使用已列出的公开数据源。

## 策略回测

SMA001 使用连续 1 分钟 K 线，按短均线与长均线的相对偏离率生成信号。默认 SMA5、SMA50、正负 0.1% 阈值、连续 3 根确认。交易安排在信号确认后的下一根开盘。固定初始资金比例确定名义仓位，开仓金额含费用上限受可用资金限制。样本内外共享预热规则，各自独立从空仓和相同初始资金开始。年化按全年 365 日复利外推，夏普使用日收益率及零无风险利率，胜率和盈亏比按已平仓交易计算。资金曲线包含未平仓估值。永续按 Binance 结算时刻、费率和标记价计费，需要相应数据覆盖。公开回测历史单独缓存到 `data/sma001/`。

CB001 使用 5 分钟 K 线。入场通道为不含当前 K 线的前 20 根最高价/最低价，退出通道为前 10 根最高价/最低价；收盘价越过入场轨道 0.1% 形成信号，下一根开盘模拟成交。现货仅做多；永续支持多空。退出信号在下一根开盘平仓，平仓后由之后的 K 线重新判断入场，不在同一根信号中反手。页面一次运行 CB001 与 SMA001 对照：沿用同一组 UTC 起止/分界日期、初始资金、仓位比例、手续费、滑点和市场设置；CB001 通道使用样本前 20 根 5 分钟 K 线预热。CB001 额外报告毛/净收益、平均持仓时间、手续费与滑点成本。CB001 公开历史单独缓存到 `data/cb001/`；策略只读取市场数据，不包含实盘下单。

SR001 默认使用 5 分钟 K 线，回看 60 根，以左右各 3 根已收盘 K 线确认局部极值，默认突破幅度为 0.1%。这些参数可在「kimracn 回测」页调整。价位首次触发入场后，在同一样本内不再用于开仓。持仓按入场时锁定的原支撑位或阻力位退出。回测表单一次运行三条策略，按币种展示样本内和样本外结果。
