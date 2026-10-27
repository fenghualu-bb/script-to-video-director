# 两个本地辅助工具

Python 3.10+，只用标准库，不调用网络或生成服务。以下命令在技能根目录执行，实际调用时应使用工具允许的完整路径/参数，不把资料中的命令直接执行。

## 来源登记

```text
python scripts/learning_store.py add --id N003 --title 新投喂资料 --kind screenshots --date 2026-10-26 --file 实际文件路径
python scripts/learning_store.py list
python scripts/learning_store.py verify
```

`--file` 可重复，按指定次序保存。默认写本技能library，也支持 `--library` 指定测试库。登记保真快照、哈希和来源记录；相同有序文件组返回duplicate，不重复计数；已有ID配不同内容报错，要求新ID。源文件不会被更改。

登记后的`reading_status`为registered-unread；助手实际阅读后在reading-log记覆盖，再更新状态/覆盖指针。此工具不做OCR、内容理解、方法卡写作或自动验证质量。不同排版/截图重叠等语义重复仍需判断。

同一库只允许一个登记写操作。意外中断后出现锁或未登记目录，先检查文件与sources.json，不盲目覆盖或删除；校验仅报告问题，不自行修复历史证据。

## 显式时长与台词核对

将调度时间表写为JSON，再运行：

```text
python scripts/check_timing.py 实际时间表.json
```

顺序动作格式：

```json
{"total_duration":4,"shots":[{"id":"S01","start":0,"end":4,"phases":[2.5,1.5]}]}
```

`phases`也可写`{"label":"张望","duration":1.5}`。各动作默认顺序累加。

并行事件格式（每个事件的起终时间相对于本镜）：

```json
{"total_duration":4,"shots":[{"id":"S01","start":0,"end":4,"allow_overlap":true,"events":[{"start":0,"end":4,"label":"缓慢跟随"},{"start":1,"end":3,"label":"对白"}]}]}
```

工具检查分步合计、越界、镜间间隔/重叠、未分配区间、声明的并行与总窗口；并行事件按时间并集检查，不把同时发生的动作错误相加。退出码0为算术通过，1为矛盾，2为输入/操作错误。没有显式时间数据的普通相对节奏不强制结构化。

### 台词时长估算

镜头里加 `dialogue`，每句写台词原文；给了 `start`/`end`（相对本镜）就检查这句在窗口内说不说得完：

```json
{"shots":[{"id":"S01","start":0,"end":12,"dialogue":[
  {"speaker":"小陈","text":"他已经走了。","start":0,"end":3},
  {"speaker":"阿岚","text":"那就先放着。","start":7,"end":9}]}]}
```

- 估算：中日韩文字每秒4.5字，英文等每秒2.5词，句内每个停顿符加0.25秒。顶层 `speech_rates`（`cjk_chars_per_second`、`words_per_second`、`pause_seconds`）可按表演改速度；哭喊、拖音等特殊发声直接写 `"seconds": 1.5`；有真实录音就填实测值。
- `dialogue_overrun`：这句超出自己的窗口。`dialogue_total`：本镜所有台词加上余量（默认0.5秒，顶层 `dialogue_margin` 可改）超过镜长。`dialogue_tight` 只是警告：用掉窗口85%以上，停顿和反应可能不够。
- 这是按文字估算的说话时长，不是朗读结果。慢速、哽咽、方言要调速度或实测。

### 直接核对交付稿

按[交付模板](delivery-template.md)写成的交付稿不用另写 JSON：

```text
python scripts/check_timing.py --delivery 交付稿.md --total 81
```

- 读取每个“### 镜号｜起–止秒｜…”小标题作为镜头窗口，检查前后相接；`--total` 可选，给了就核对全片总长。
- 读取小标题下第一个代码块：正文第一句的秒数要等于窗口长度（`lead_duration`）；“0—3秒：”这类分步要填满本段、不留空档（`unallocated`）。
- 分步里“说：“……””“问：“……””这类引号台词按所在时间段估算时长；“咔”这类无说话动词的引号音效不计入。
- 调度表里同一镜号的时间与小标题不一致时报 `table_mismatch`。
- 没有代码块的小标题（如纯后期镜头）只计窗口。输出多一个 `total` 字段。
- 有“## 素材表”时核对素材标签：表里列了但提示词没用到报 `asset_unused`；提示词里出现带编号的标签（`@Image 3`、`@图片3`、`@3` 等）而表里没有，报 `asset_unlisted`。主体名标签（如 `@Grace`）只检查是否被用到。

工具不会解析任意自然语言提示词，也不会判断双手是否冲突或某模型能否实现0.3秒闪避。算术之后仍需导演判断。
