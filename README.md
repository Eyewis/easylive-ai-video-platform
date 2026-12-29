# EasyLive AI 视频搜索与后端工程实践

EasyLive 是一个视频社区后端学习项目，覆盖投稿审核、播放互动和创作者数据统计。我在既有 Spring Boot 工程上接入了 Python 搜索 Agent，并用隔离的本地压测环境验证点赞幂等、接口吞吐和 AI 搜索限流。

本仓库提供可离线运行的 Python Agent，以及 Java 后端的架构、集成说明和脱敏实测证据。Java 工程和前端的源码发布范围见[来源与许可](THIRD_PARTY_NOTICES.md)。

| 工程主题 | 实测结果 |
| --- | --- |
| 点赞幂等 | 同一账号并发提交 50 次点赞，只新增 1 条动作、增加 1 次计数并产生 1 条消息 |
| 点赞与取消吞吐 | 单机 50 并发，**637.88 QPS**，**P95 147.881 ms**，19,168 个计量请求中 0 个错误 |
| AI 搜索限流 | 4 条请求占用并发许可时，6/6 条额外请求收到业务码 429，释放许可后恢复 |
| 日统计补算 | 使用真实 Java 服务类和 Redis、MyBatis 替身验证了播放、粉丝、评论、点赞、投币五项 |

[压测环境、方法与证据](performance/README.md)

> **English summary**  
> EasyLive is a Spring Boot video-community study project with an independently runnable Python tool-calling search agent. Local measurements cover idempotent likes, like/unlike throughput, and Redis-based rate limiting and semaphore-based admission under a mocked model.

## 架构

下图展示完整本地工程的集成关系。公开副本中的可执行部分是 Python Agent 和示例视频目录。

~~~mermaid
flowchart LR
    User["用户端"] --> Web["Spring Boot Web API"]
    Admin["审核人员"] --> Ops["Spring Boot 管理 API"]
    Web --> Domain["公共服务与 MyBatis"]
    Ops --> Domain
    Domain --> DB["MySQL"]
    Domain --> Cache["Redis 会话、缓存与播放统计"]
    Domain --> ES["Elasticsearch 与 IK"]
    Web --> Queue["RabbitMQ 转码与播放事件"]
    Queue --> Worker["Web 模块消费者"]
    Worker --> Domain
    Worker --> Media["FFmpeg 转码与 HLS 文件"]
    Web --> Gate["按来源 Redis 冷却与 JVM Semaphore"]
    Gate --> Agent["Python 搜索 Agent"]
    Agent --> Model["DeepSeek 或模拟模型"]
    Agent -->|"请求内凭据和关键词"| Web
~~~

| 层 | 技术与职责 |
| --- | --- |
| Java 后端 | Java 8、Spring Boot 2.7.18、MyBatis、MySQL、Spring AOP |
| 缓存与检索 | Redis 存储会话、冷却键和播放统计，Elasticsearch + IK 召回标题与标签 |
| 视频处理 | RabbitMQ 投递任务，Web 消费者调用 FFmpeg 生成 HLS 文件 |
| Agent | Python 3.9+ 标准库，DeepSeek Chat Completions Tool Calling |

本地 Java 工程分为 `easylive-web` 用户接口与消费者、`easylive-admin` 审核与管理接口、`easylive-common` 业务服务与基础设施集成。

## 核心流程与技术难点

- **点赞、事务和消息。** 写入 API 接收目标状态 `liked`。动作表以视频、评论、动作类型和用户组合约束唯一性。服务在事务内处理新增、重复键和取消，只有成功插入或实际删除才修改视频聚合计数。AOP 读取业务返回值，只有新点赞才进入消息记录逻辑。
- **投稿、转码和审核。** Web 接收分片并保存投稿信息。RabbitMQ 消费者处理视频文件，更新转码结果，供后台审核与通过后发布。FFmpeg 的长耗时处理位于消费链路。
- **日统计和补算。** 定时任务处理前一日数据，服务也接受指定日期。播放量按视频从 Redis 取数后归并到作者，其他指标由 MyBatis 查询聚合。补算在事务内按日期删除旧统计，再批量写入当日结果。
- **Agent 检索与结果约束。** Java 将问题转给 Python。模型用 `search_videos` 请求候选，Java 从 Elasticsearch 召回并从 MySQL 补齐信息。Python 校验工具调用和候选 ID，最多两次搜索、返回最多五条推荐。Java 回查已发布视频组装卡片。
- **两层限流。** Java 用 Redis 原子设置带 6 秒 TTL 的来源地址冷却键，用单 JVM 的四许可 `Semaphore` 限制在途搜索。候选回调受当次凭据和调用次数约束。请求结束时回收凭据并释放许可，为回调保留处理能力。

## 二次开发贡献

| 范围 | 内容 |
| --- | --- |
| AI 搜索集成 | 新增 Java AI 搜索与候选回调接口、Redis 冷却和并发闸门，复用站内检索与视频查询，并处理 ES 空结果 |
| Agent | 实现工具循环、候选约束、服务化和 DeepSeek 适配。保留可以走一次检索及改写后两次检索的离线示例 |
| 验证 | 建立隔离数据和压测脚本，检查点赞状态、缓存回源、Java/Python 搜索限流和性能样本 |
| 复用基础 | 投稿、审核、互动与统计属于 EasyLive 原有业务底座。本仓库展示这些机制和实测口径 |

## 快速启动

在仓库根目录执行。离线示例使用合成视频目录和脚本模拟模型，Python 3.9+ 足够。

~~~bash
python -B video_search_agent.py --demo first
python -B video_search_agent.py --demo redis
~~~

`first` 走一次检索并返回 Spring Boot 示例。`redis` 先用宽泛关键词检索，再改写关键词，最终选出缓存穿透实战视频。

拥有获准使用的 EasyLive Java 工程时，可根据下表配置环境变量，启动 `python -B video_search_service.py` 接入实际站内目录。服务监听回环地址，由 Java 调用 `POST /search`。通过 `--online "想看 Spring Boot 接口开发实战"` 也可显式请求 DeepSeek，目录使用内置示例，会产生模型用量。

| 环境变量 | 用途 |
| --- | --- |
| `DEEPSEEK_API_KEY` | 由终端环境提供，两个离线示例均可直接运行 |
| `DEEPSEEK_MODEL` | 模型别名，默认 `deepseek-flash` |
| `EASYLIVE_AGENT_PORT` | Python 回环监听端口，默认 `8091` |
| `EASYLIVE_WEB_URL` | Java Web 回调地址，默认 `http://127.0.0.1:7071` |

[环境变量示例](.env.example)列出变量名和公开默认值。脚本读取进程环境。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [video_search_agent.py](video_search_agent.py) | 工具调用循环、候选约束、离线和在线 CLI |
| [video_search_service.py](video_search_service.py) | Java 集成用 HTTP 服务和候选目录适配 |
| [performance/](performance/) | 脱敏报告、功能验证和吞吐汇总 |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | Java 底座来源和发布范围 |

发布准备已运行两个离线 Agent 示例，并从历史采样复算点赞吞吐和尾延迟。统计补算使用替身测试验证服务逻辑。Java 全栈压测、RabbitMQ 转码与真实模型调用属于其他验证口径，详见[结果与边界](performance/README.md)。
