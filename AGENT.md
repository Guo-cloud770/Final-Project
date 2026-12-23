# Agent 自动交易

## 不用密钥也可以运行

打开“交易 → Agent 自动交易”，先选“内置策略”和“仅建议”，选择标的后点“运行一次”。内置策略在现价高于昨收且空仓时给出买入信号，在现价低于昨收且有可卖持仓时给出卖出信号，其余情况观望。它是可复现的规则示例。

如果想用独立接口演示，双击项目中的 `start-agent.cmd`，保留命令行窗口。打开 [本机接口健康检查](http://127.0.0.1:8766/health)，确认 `ready` 为真。然后在交易页改选“本机接口”，端口保留 8766 即可。独立接口的示例策略设有 0.5% 的涨跌阈值，在 `bridge.py` 中可修改 `local_strategy`。若端口已被占用，运行 `python bridge.py --port 8767`，交易页面也填写 8767。

所有市场都使用公开报价。Agent 只在报价时间可以核验且距当前不超过 60 秒时运行。休市、数据源延迟过长或只有离线快照时，任务会停止，不会调用模型。已提交的委托仍须等到出现新的成交量才可成交。想在休市时演示接口，可使用下方 PowerShell 示例单独验证本机服务。

## 一次任务能做什么

- 默认只给建议。明确切换到“自动模拟下单”后，服务端才会根据有效信号提交模拟市价委托。所有委托仅作用于本机虚拟账户。
- 每个用户一次只运行一个任务，锁定一个市场、一个标的和一种行情来源。只允许 1 倍多头。存在待成交委托、杠杆仓位或空头仓位时，该标的会停止运行。
- 单笔预算取输入值、初始资金的 10%、50,000 本币三者中的最小值，买入还要受可用资金限制，卖出不能超过可卖数量。买卖均按参考价上浮 1% 的名义成交额和模拟手续费确定最大数量，再按市场数量步长向下取整。市价保护幅度为 1%，计入滑点后越过保护价撤销余单。部分大额期货在 1 倍杠杆下无法满足预算限制，记录中会显示最低所需金额。
- 每次任务最多 20 轮、30 分钟或 3 笔模拟委托，任一限制触发即停止。首轮立即运行，后续各轮间隔 30 至 600 秒。页面离开后服务仍可继续运行。点“停止任务”、退出登录、切换账号、重置账户或停止本地服务均会终止任务。关闭浏览器标签页不会停止服务器。停止后已提交的挂单仍有效，需要到交易页撤单。
- 自动提交之前会重新取价并核对仓位。持仓变化、失去报价、来源切换、账户爆仓或价格偏离超过 1% 时停止提交。真实报价下的挂单计入委托上限，后续撮合仍受单笔预算和 1% 价格偏离限制。成交条件详见 [交易规则](TRADING.md)。
- 服务只接受一个方向字段，额外字段、缺失字段、无效方向、异常响应均会停止任务。模型不能指定证券、数量、价格、资金账户或杠杆。最近 30 条事件仅保存在内存中，可在运行记录查看，委托记录保存在本机交易账本。

## 自己编写本机接口

模拟盘只向指定端口的 `http://127.0.0.1:端口/decide` 发送 JSON，不接受自定义远程地址。端口范围为 1024 至 65535。服务应在 85 秒内答复，不支持重定向。此接口只接收本机应用或脚本请求，不开放网页跨域调用。使用共享电脑时，请确认端口由自己的程序监听。

启动独立接口后可直接在 PowerShell 验证。

```powershell
$body = @{
  provider = 'local'
  market = 'CN'
  symbol = 'sh600000'
  simulated = $false
  price = 11.00
  prev = 10.80
  held = 0
  available = 0
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8766/decide' -ContentType 'application/json' -Headers @{'X-Paper-Agent'='1'} -Body $body
```

`held` 和 `available` 分别代表持仓总数和可卖数量，`prev` 为上一参考收盘价。`provider` 可填 `local`、`harness` 或 `trae`。答复只能是 `{"action":"buy"}`、`{"action":"sell"}` 或 `{"action":"hold"}`。上面的示例会返回买入信号，直接调用接口本身不会产生交易。

## 接入 TRAE CN 或 DeepSeek Harness

两个选项通过项目提供的本机文件桥接。需要自行运行对应工具，并允许其读取指定的收件箱、写入答复。选择名称不会自动登录或启动外部软件。可参考 [TRAE CLI 概述](https://docs.trae.cn/cli_about-trae-cli) 和 [DeepSeek Harness 项目说明](https://deepseek.com/harness/)。

1. 启动 `start-agent.cmd`。在外部工具里打开项目下相应的收件箱。TRAE CN 使用 `local/bridge/trae/`，DeepSeek Harness 使用 `local/bridge/harness/`。目录可事先建立，桥接程序收到请求时也会创建它。
2. 在外部工具中设置如下任务，再在交易页选择对应的接入方式并运行。

> 只在当前收件箱内工作。接下来两分钟，每隔两秒查看一次新出现的 *.request.json。读取 context 中的虚拟行情与持仓，给出一个课堂模拟交易方向。如果不确定就观望。在 deadlineUnix 之前，把仅含 action 字段的 JSON 写入同目录下 responseFile 指定的文件，action 只能为 buy、sell、hold。不要修改请求文件，不要读取其他目录，不要提交任何真实订单。

3. 每轮都生成独立文件名。桥接程序等待 70 秒，读取合法答复后删除本轮请求和答复。超时会移除请求并返回 HTTP 504，后到的答复不会被下一轮复用。请根据外部工具的执行能力设置足够间隔。若工具无法连续监听，可先运行一次并手动写入指定文件验证协议。

## 可选的云端服务

使用云端服务时填写对应平台提供的模型 ID 和 API Key。聊天应用的普通登录密码不要填入此处。外部服务可能收费，服务商将收到所选标的、市场、模拟标记、现价、昨收、虚拟持仓数量与可卖数量。程序不会发送账号、联系方式、密码或完整账户余额。密钥只供运行中的服务调用鉴权使用，不写入数据库或运行记录。任务停止时丢弃待处理结果，已发出的外部请求仍可能被服务商处理和计费。

| 界面选项 | 实际请求协议及官方资料 |
| --- | --- |
| ChatGPT | [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create) |
| Claude | [Anthropic Messages API](https://platform.claude.com/docs/en/build-with-claude/working-with-messages) |
| DeepSeek API | [DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) |
| 豆包 | [火山方舟对话接口](https://docs.volcengine.com/docs/ark/chat-api?lang=zh)，填写已开通的模型或接入点 ID |
| Kimi | [Kimi Chat Completions](https://platform.kimi.com/docs/api/chat)，使用中国大陆接口 |

在项目目录运行 `python -m unittest discover -s tests -p "test_agent.py" -v` 验证任务和接口。测试使用本机临时端口、临时数据库与模拟云端响应，不需要密钥。云端服务仍需用各自有效凭据才能实际调用。
