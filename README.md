# 河湾社区电台延时播出服务

晚间开放麦使用冻结的来电和台标素材。导播校样并发行固定排程，播出员逐拍送出，交班人员根据实播首执领取固定收场单。播放采用本地整数样值日志模拟，不连接声卡或外部流媒体。

## 运行

使用 Python 3.11 标准库。从项目根目录打开两端，各用一个 SQLite 文件。

```sh
python3 -B -m program.director --db director.sqlite --port 8601 --peer http://127.0.0.1:8602
python3 -B -m air.service --db air.sqlite --port 8602 --peer http://127.0.0.1:8601
```

两端可按任意顺序启动。重开时使用原库路径，已有素材、计划、待播、首执和收场结果保留。节目进入播出端后，已有本地指令的拍可在导播端离线时照常送出。

```sh
python3 -B check_project.py
python3 -B demo.py
```

`check_project.py` 由平台物化，发现 `tests` 包中的完整 unittest 套件。`demo.py` 在临时目录运行独立的真实 HTTP 演练，验证逐拍和下游结果后输出场景记录。

## HTTP 请求

POST 为 UTF-8 JSON 对象。源号、场号和请求号可用字母、数字、下划线及连字符，长度 1 至 64。接口数字是有符号 64 位整数，布尔值和浮点数无效。以下路径的字段名与 JSON 示例一致。

| 服务 | 方法及路径 | 请求示例 | 正常结果 |
| --- | --- | --- | --- |
| 导播 | `POST /sources` | `{"source":"calls","kind":"caller","start":10,"end":12,"frames":[{"position":10,"sample":71},{"position":11,"sample":0},{"position":12,"sample":73}]}` | 200，冻结的来源及原帧 |
| 导播 | `POST /programs` | `{"show":"evening","caller":"calls","station":"ident","start":20,"end":27,"delay":2,"station_start":23,"mode":"preview"}` | 200，逐拍校样；用 `release` 正式发行 |
| 导播 | `POST /dispatches` | `{"show":"evening","beat":20,"request":"send-20"}` | 200 已接纳或 202 待核，均带绑定的 `command` |
| 播出 | `POST /air` | `{"show":"evening","beat":20,"request":"air-20"}` | 200 实播首执或 202 待齐 |
| 播出 | `GET /receipts/evening/air-20` | 无请求体 | 200 原实播首执 |
| 导播 | `POST /closeouts` | `{"show":"evening"}` | 200 固定单或 202 待齐 |
| 导播 | `GET /closeouts/evening` | 无请求体 | 200 固定单 |

`station` 素材同样用 `/sources` 冻结，`kind` 为 `station`。演练中的 `ident` 由原帧 0、1 的样值 90、91 组成。源的起末位置、节目的起末拍均计入范围。台标从指定拍连续占位，可以占在来电资格起拍之前。来电从起拍加延时起填入未占用拍，保持原帧顺序。节目余拍为 `kind: silence`，`source` 和 `position` 为 null，`sample` 为 0。来电提交的零值仍有 `kind: caller`、原源号和原位置。

校样不占正式场号。首次成功发行固定节目参数和逐拍内容。同参重办冻结、发行或已确认的派发取得各自原结果。有效范围内的当前拍缺指令时，原送播号绑定该拍并返回 `status: waiting`。首次走拍需要知道冻结窗口，暂未核到窗口时返回 `status: window_pending`。在实播提交后，同参重投返回原首执，即使已经走到后续拍。首执和收场行均有 `beat`、`kind`、`source`、`position`、`sample`、`receipt`，首执另带 `show` 和 `request`。固定单的 `duration_beats` 为实播行数，节目静音也计入。

未知的素材、节目或待领取项返回 404。缺帧、重复原位置、非法参数、台标越界或容量不足返回 422。已绑定原号的参数冲突、首次跳拍或节目走完后新送播返回 409。欠实播时收场返回 202 和 `missing` 拍清单，证据暂时不可核时 `missing` 为 null。GET 查询无播放副作用。派发的接纳确认仅表示该拍已持久进入播出端。

内部 HTTP 路径在两端之间传递已签窗口、原派发和实播首执快照。测试用环回转发器扣留原 HTTP 请求或丢弃已提交后的回包，用同一库关闭并重开服务，演练正常值班恢复流程。
