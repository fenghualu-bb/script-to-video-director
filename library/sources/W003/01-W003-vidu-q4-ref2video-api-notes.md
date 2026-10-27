# W003 阅读笔记：Vidu API《Reference to Video》（viduq4-preview）

- 网址：https://platform.vidu.com/docs/api-reference/video-models/vidu-q4-preview/reference-to-video
- 发布者：Vidu；页面未标日期；读取日期 2026-10-26，通过内置浏览器全文阅读。
- 版权说明：仅保存改写要点。

## 能力事实（官方 API 文档）
- 接口 reference2video，模型 viduq4-preview；该模型暂不支持“主体（subjects）调用”方式，改为直接传 images。
- images：1–15 张，png/jpeg/jpg/webp；sounds：0–3 段 mp3，每段 3–12 秒，用于声音一致。
- prompt 最长 20000 字符；用 [@主体名] 表示主体，示例用 @1、@2 代表第 1、2 个参考。
- 时长 3–16 秒（默认 5）；画幅 1:1、9:16、16:9、3:4、4:3；分辨率 540p–4K；默认同时输出音视频。
- 模型说明称支持智能切换机位、多机位一致性更好。

## 可迁移机制
- 当平台用上传顺序编号引用（@1、@2）时，交付稿要写清“第几张图是谁/什么”，上传顺序就是契约。
- 不同版本支持的引用方式不同（主体名 vs 序号），写正式稿前按目标版本核对。

## 搜索摘要中未核实的说法（不计证据）
- 旧版 q1/q2/q3 的 subjects 列表、每个主体 name+images+voice_id、最多 7 个主体等，来自搜索摘要，本轮未读到对应页面。
