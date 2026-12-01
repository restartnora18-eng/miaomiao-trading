# 系统架构与验证边界

## 数据和执行边界

`crypto_data/layer.py` 将 Binance 公开数据写入本地 SQLite，`crypto_data/research.py` 提供研究指标。`crypto_data/freqtrade_adapter.py` 读取本机 Freqtrade REST 状态及 Feather 历史 K 线；`freqtrade_download.py` 调用外部 CLI 下载。交易所、现货/永续、交易对、周期、UTC 时间与来源在适配层分别标识。Binance 和 OKX 数据不拼接。

`crypto_data/dashboard.py` 提供本地网页和任务接口。`strategy_manager.py` 将 SMA001、CB001、SR001 的自研模拟结果与 Freqtrade 回测结果并列展示，保留原始输出。`hyperopt_manager.py` 只优化 SMA001，并在未参与搜索的后续区间独立回测；候选参数保存在本地忽略目录，不修改默认参数。

Freqtrade 是外部进程和数据目录。当前 CLI 适配按 `<freqtrade-root>/user_data/data/okx` 定位根目录，并查找根目录下的 `.venv/bin/freqtrade` 与 `config.json`；其他布局尚未验证。仓库内 `ft_strategies/` 是本项目编写的适配策略；没有复制 Freqtrade 官方源码。Python 运行依赖见 `requirements.txt`，Freqtrade 需按其官方文档单独安装。

## 策略与回测

- SMA001：默认短/长均线为 5/50 根，偏离阈值 0.1%，连续确认 3 根。
- CB001：默认入场/退出通道为先前 20/10 根 5 分钟 K 线，突破幅度 0.1%。
- SR001：默认 5 分钟 K 线、60 根回看、左右各 3 根已完成 K 线确认极值，突破幅度 0.1%。

自研模拟器和 Freqtrade 使用不同撮合及资金规则。固定滑点、钱包约束、区间末强制平仓、交易所精度和夏普率口径不能完全统一；界面展示差异，不调整任一引擎原始结果。任务串行执行以控制内存占用。参数优化当前仅有 SMA001 的小规模功能验证，不构成收益保证。

## 上游与许可证

数据处理模块参考 FinRL-Trading 的 `src/data/data_processor.py`，沿用部分指标公式、数据存储思路及 `get_price_data` 命名；本仓库保留 Apache-2.0 文本及适配来源说明。`LICENSE-chanGy` 是项目中已有的 MIT 许可声明。Freqtrade 官方项目声明 GPL-3.0-only；本仓库通过其公开接口调用单独安装的程序，未纳入其源码。正式发布前需再次确认仓库自身代码的许可归属及所需声明。
