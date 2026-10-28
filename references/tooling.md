# 两个本地辅助工具

Python 3.10+，只用标准库，不调用网络或生成服务。以下命令在技能根目录执行，实际调用时应使用工具允许的完整路径/参数，不把资料中的命令直接执行。

## 来源登记

```text
python scripts/learning_store.py add --id N003 --title 新投喂资料 --kind screenshots --date 2026-10-26 --file 实际文件路径
python scripts/learning_store.py list
python scripts/learning_store.py verify
python scripts/learning_store.py feedback
```

`feedback` 列出 `library/feedback/` 里还没有“已合并至 …”行的反馈，每条给出标题、场面、模型与输入、适用范围、相关方法、改法和证据状态，供开写前挑选相关条目（SKILL.md 制作约定第8条）。加 `--all` 同时列出已合并的。它只按字段列出，不判断哪条适用。

`--file` 可重复，按指定次序保存。默认写本技能library，也支持 `--library` 指定测试库。登记保真快照、哈希和来源记录；相同有序文件组返回duplicate，不重复计数；已有ID配不同内容报错，要求新ID。源文件不会被更改。

登记后的`reading_status`为registered-unread；助手实际阅读后在reading-log记覆盖，再更新状态/覆盖指针。此工具不做OCR、内容理解、方法卡写作或自动验证质量。不同排版/截图重叠等语义重复仍需判断。

同一库只允许一个登记写操作。意外中断后出现锁或未登记目录，先检查文件与sources.json，不盲目覆盖或删除；校验仅报告问题，不自行修复历史证据。

## 成片回看抽帧

```text
python scripts/review_frames.py 成片.mp4 --delivery 交付稿.md --shot S01
python scripts/review_frames.py 成片.mp4 --beats 0-3,3-6,6-9 --every 1
```

- 需要本机有 ffmpeg、ffprobe 和 Pillow。默认每秒一帧，另在每拍开头、中间、末尾各取一帧。
- 输出到“视频名-review”文件夹（可用 `--out` 改）：`frames/` 单帧、`sheet-*.jpg` 带时间与拍号标签的联系表、`review.md` 空验收表。
- 拍可以从交付稿读（`--delivery` 加 `--shot`），也可以手写 `--beats`。都不给时整段算一拍。
- 只抽静帧：帧间流畅度、口型和声音要人看视频确认。验收表与失败类型见[回看与验收](review.md)。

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
- 读取小标题下第一个代码块：正文第一句若写了秒数，要等于窗口长度（`lead_duration`）。拍有两种写法都认：金标准的“▶ 0-3秒 · 拍名”（也认“【0—1秒｜拍名】”），后面几行都属于这一拍；以及“0—3秒：……”。各拍要填满本段、不留空档（`unallocated`）。
- 元素预算警告：一个代码块里出现超过 4 个不同的素材标签，给 `refs_over_budget`；出现闪回、多年后、次日、时间省略等词，给 `time_jump_in_generation`，提示拆成新的一次生成（见[金标准结构](gold-structure.md)第二节）。
- 反例设计警告（2.1.0，来自用户否定的视频 13、视频 7，原提示词在 `tests/fixtures/negative_*.md`）：
  - `cross_cut_line_unanchored`：有台词，写了“画外……继续”“无缝继续”“连续覆盖两镜”，却没写切点落在句子哪里（“说完……切”“换气……切”）。附 `spoken`（按实测 5 字/秒估的台词秒数）和 `duration`，对比看有没有空时长。
  - `scene_ref_framing_unbounded`：同一句里有素材标签和场景参考（整体视角、空场、观察室、房间、场景图等），全文没有“不复制／不继承／不沿用……机位／取景／景别／视角／构图”。
  - `body_object_relation_missing`：写了台、桌、柜和站、撑、搭在、俯身、靠近等接触，却没写身体位置（台体外、腰臀、双脚着地、离台沿、坐在、不站起等）。
  - `in_display_reference`：同一句里有素材标签和“映射到／显示在／投影在……”，提示改用首帧或后期合成。
  - 校准（2026-10-27）：15 条金标准原文都不触发；两条反例按预期触发；改后的 v2 稿不触发。只“台词少、沉默长”不报——多数金标准用密集表演填满沉默，曾按此规则试过，15 条误报 7 条，已弃用。这些是关键词规则，只能提示，不能证明写法正确。
- 分步里的引号台词按所在时间段估算时长，两种写法都认：动词式“小陈说：“……””“她问：“……””，以及剧本式“阿岚：“……””“画外音：“……””“@Image 1：“……””。冒号前是字幕、屏幕文字、文案、标题、口号、落版、价格、音效、声音、标签等文字或声音栏位的，不算台词；“咔”这类没有说话人的引号音效也不计入。
- 同一代码块里同一句台词出现两次以上，给 `dialogue_repeated` 警告（制作约定第4条：每句台词在一镜正文里只出现一次）。
- 调度表里同一镜号的时间与小标题不一致时报 `table_mismatch`。
- 没有代码块的小标题（如纯后期镜头）只计窗口。输出多一个 `total` 字段。
- 素材标签按完整标签匹配，大小写和空格不计（`@image1` 等于 `@Image 1`），但 `@Image 10` 不算用了 `@Image 1`，`@Gracey` 也不算 `@Grace`：
  - 表里列了、提示词里没有按完整标签用到，报 `asset_unused`。
  - 提示词里出现的 @ 标签，无论带编号（`@Image 3`、`@图片3`、`@3`）还是主体名（`@Grace`、`@小美`），表里没有就报 `asset_unlisted`；没有素材表时，正文里出现任何 @ 标签都会报。
  - 表里同一标签列了两行，报 `asset_duplicate`。
  - 邮箱里的 @ 不当标签。中文主体名后面紧跟正文时，按表里最长的标签匹配；表里只有 `@小美` 时，正文的 `@小美妈妈` 会被当成 `@小美`，这种情况要人工看。
- 素材表某行写着产品、包装、瓶、标签、logo 等，而引用它的镜头又写了“标签留白”或“不出现任何文字/标志”，给 `text_ban_vs_product_label` 警告：产品自带标签要按参考保真，见[提示词](prompt-writing.md)“声音与对白”。
- 警告（`warnings`）不影响退出码，但交付前要逐条看。

工具不会解析任意自然语言提示词，也不会判断双手是否冲突或某模型能否实现0.3秒闪避。算术之后仍需导演判断。
