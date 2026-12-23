# 交易日历和报价时间

**美国市场的时刻统一显示为北京时间（UTC+8）。** 美股、美国指数、美股期权和美国期货的报价、分时、五日、逐笔明细、异动提示和开收市时刻，都按行情或交易安排发生当日的时差换算。美国进入夏令时后，同一常规时段在北京提前一小时。切换电脑时区不会改变这些时刻。

**日历和 K 线按交易所所属交易日标日期。** 例如美股 2026 年 12 月 21 日的常规交易从北京时间 12 月 21 日 22:30 持续到 12 月 22 日 05:00。查看收盘时的分时点会看到 12 月 22 日 05:00，对应的日 K 日期仍为 12 月 21 日。周 K 和月 K 取该周期最后一个有日线数据的交易日，未结束的周期标到最新交易日。模拟撮合、成交量归属和休市判断沿用交易所时间。

日历默认列出 14 个自然日，标明节假日、周末和提前收市。午间休市时“下次开盘”指当天下午复市。报价取自数据源，休市或成交稀少时可能保留较早的行情。日历无法预报临时停市、个股停牌、熔断或交易所临时调整。

## 日历范围

[CME 比特币和微型比特币期货](https://www.cmegroup.com/markets/trade-24-7) 使用独立七日制时钟。两者的分时图全年固定显示北京时间 07:00 至次日 06:00，06:00 之后保留该图，07:00 换日。常规维护在北京时间周二至周六凌晨，夏令时为 05:00–05:02，标准时间为 06:00–06:02。周六另有一次维护，夏令时为 15:00–17:00，标准时间为 16:00–18:00。五日图分组和清算按 CME 交易日处理。周末和非营业日的交易通常归到下一营业日清算，详见 [CME 清算安排](https://www.cmegroup.com/clearing/files/cryptocurrency-guidelines.pdf)。纽约黄金仍使用金属期货时段。

| 市场 | 已核对的交易所日历 | 常规时段及限制 |
| --- | --- | --- |
| A股、所选境内 ETF 期权及股指期货 | [上交所 2026 年休市公告](https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml) | 北京时间 09:30–11:30、13:00–15:00。按所选产品的日盘展示，周末调休上班日仍休市。[上交所交易时间](https://english.sse.com.cn/access/stockconnect/settlement/)列出了集合竞价等细分阶段。 |
| 港股 | 港交所 [2026 年通告](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2025/ce_SEHK_CT_075_2025.pdf) 和 [2027 年通告](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/SEHK/2026/cc_SEHK_CT_077_2026.pdf) | 香港时间 09:30–12:00、13:00–16:00。半日市只展示上午时段。部分证券常规交易结束后另有[收市竞价](https://www.hkex.com.hk/Services/Trading-hours-and-Severe-Weather-Arrangements/Trading-Hours/Securities-Market?sc_lang=en)。 |
| 美股、美股期权 | [纽交所 2026–2028 年交易日历](https://www.nyse.com/trade/hours-calendars) | 首页美国指数使用下表中的常规时段。部分期权比常规收盘晚 15 分钟结束，半日市也可能延长 15 分钟。 |
| 美期 | [CME Globex 2026–2027 年假期安排](https://www.cmegroup.com/trading-hours) | 北京时间，夏令时通常为周一 06:00 至周六 05:00，标准时间为周一 07:00 至周六 06:00。周二至周五通常分别在 05:00–06:00 或 06:00–07:00 维护。各品种安排不同，节日窗口标注为待核，省略未来 14 天列表。[微型标普500合约时段](https://www.cmegroup.com/markets/equities/sp/micro-e-mini-sandp-500/specs)可作参考。 |

## 美股个股的北京时间表

下表参考 [Robinhood 24 Hour Market](https://robinhood.com/us/en/support/articles/24hour-market/)。“次日”指交易日日期的下一自然日。夜盘、盘前、常规和盘后属于同一交易日，节假日按交易所安排调整。可用时段取决于交易场所、证券和行情权限。

| 交易时段 | 美国夏令时（北京时间） | 美国标准时间（北京时间） |
| --- | --- | --- |
| 夜盘 | 08:00–16:00 | 09:00–17:00 |
| 盘前 | 16:00–21:30 | 17:00–22:30 |
| 常规 | 21:30–次日 04:00 | 22:30–次日 05:00 |
| 盘后 | 次日 04:00–08:00 | 次日 05:00–09:00 |
| 半日市常规收盘 | 次日 01:00 | 次日 02:00 |
| 半日市盘后结束 | 次日 05:00 | 次日 06:00 |

## 日历维护

截至 2026 年 12 月 20 日，在[上交所休市安排](https://www.sse.com.cn/disclosure/dealinstruc/closed/list/)中尚未查到 2027 年全年公告。境内 2027 年仅参考[国务院办公厅公布的节假日](https://chinajob.mohrss.gov.cn/h5/c/2026-11-09/635850.shtml)提示节日名称，工作日显示“日历待核”。跨越未核实的日期时，系统不推算下一次开盘。日历数据随项目打包，运行时不联网下载。

换算美国市场时刻时，优先使用系统的 `America/New_York` 时区数据。Windows 缺少时区数据库时，按 [NIST 夏令时规则](https://www.nist.gov/pml/time-and-frequency-division/popular-links/daylight-saving-time-dst)换算。适用年份内，美国夏令时从三月第二个周日开始，十一月第一个周日结束。

更新日历时，请同步维护 sessions.py 的年份、休市日期、提前收市日期及测试。运行 `python -m unittest discover -s tests -p "test_sessions.py" -v` 可检查节日、午休、半日市、跨年和夏令时边界。
