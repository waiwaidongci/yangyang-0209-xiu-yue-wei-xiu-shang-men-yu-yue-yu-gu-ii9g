# 修约 · 维修上门预约预估

江湾家修的 19 名维修师傅按片区和工种出车。预约入口曾把尚未成熟的触达纳入转化，第三方回调延迟导致历史报告漂移，调度关停后推广入口继续投放。本服务接收预约档位和触点回调，用事件时间与观察时点冻结样本，发布分渠道预估，在线给推广计划端生成受档位容量约束的建议。

## 启动与演示

Python 3.11.2，无需安装应用依赖。仓库根目录下运行以下命令，`demo` 在临时 SQLite 数据库中播种并完成完整流程。

```bash
python3 -m app demo
python3 -m app seed
python3 -m app commands --role operator
python3 -m unittest -v
```

使用 `python3 -m app --database ./data/workspace.sqlite3 call <命令> --body '{}' --role operator` 操作本地库。例如调用 slot-status，输入 {"slot":"VAN-18","at":1800000000}。

```bash
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19728/health
docker compose exec -T api python3 -m app demo
docker compose down
```

HTTP 先通过 `POST /session` 获取 JWT，再将它放在 `Authorization: Bearer <token>` 请求头。`GET /commands` 列出当前角色可执行的操作，`POST /commands/<命令>` 接收 JSON 并返回结构化结果。外部请求走 gateway，Python API 处理业务，worker 处理后台检查，storage 创建一致性快照，audit 顺序校验操作记录。数据库使用 SQLite WAL，Compose 数据卷在普通重启后保留。

| 角色 | 本地示例密码 | 职责 |
| --- | --- | --- |
| viewer | viewer-demo | 读取业务结果 |
| operator | operator-demo | 登记来源数据并处理业务 |
| admin | admin-demo | 签发生效与处置异常 |

设置 `SERVICE_SECRET` 与 `SERVICE_PASSWORD_*` 可替换示例凭证。`SERVICE_PORT` 指定 Compose 发布端口。详见 [HTTP 接口](docs/http.md) 和 [值班手册](docs/shift-guide.md)。

## 目录结构

```
app.py              命令行及后台服务入口
domain/             领域业务、SQLite 表定义及演示数据
  commands.py       HTTP 和 CLI 共用的操作路由及角色限制
  fields.py         服务输入范围、字段和时点校验
  schema.sql        初始业务表和约束
  migrations/       追加业务模块的版本化数据库结构
  seed.py           幂等初始化与完整演示流程
  schedule.py        维修档期和容量
  touches.py         曝光和异步预约事件
  labels.py          成熟样本封存与去重归因
  staffing.py        短信样本封样、回执/班表逐单对账与各班备工决策
  models.py          在线估计与发布口径
  offers.py          投放建议与再次验位
runtime/            JWT、JSON HTTP 与网关、WAL 存储、后台与审计
docs/               HTTP 接口、运行与恢复手册、具体业务规则及班次操作
  staffing.md       短信封样备工对账（59/61 秒窗口、分歧单、16/17 户、幂等回查、96 KiB）
fixtures/           可直接阅读及由初始化加载的业务样例
tests/              真实 SQLite 隔离测试，按领域模块组织
Dockerfile          固定 Python 3.11.2 基础镜像
docker-compose.yml  API、转发、处理、快照与审计五个服务
pyproject.toml      项目元数据和测试发现规则
requirements.txt    应用依赖声明
```

许可证见 [LICENSE](LICENSE)。
