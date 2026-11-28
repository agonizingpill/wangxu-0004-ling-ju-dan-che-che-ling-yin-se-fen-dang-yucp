# 铃距 · 单车车铃音色分档

石阶骑行工坊每周三在不同教室办维修课，需要主铃和回声铃听感接近的教学套件。录音员现在把测次填入表格，听完独立车铃再两两匹配。录音位错记、不同批次用同一套分档阈值和同枚铃重复占盒，都会让发到不同教室的成套教具出错。

本服务接收工坊的台架和走廊录测，每批封档后提取基频、延音与声压衰减，用参考批拟合音色簇。出库员据此将同档铃配盒，第二名员工确认后把交付记录交给教具领用人。

## 启动与访问

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18423/health
curl -fsS http://127.0.0.1:18423/openapi.json
docker compose exec -T backend python -m scripts.seed_demo
```

| 角色 | 用户名 | 演示密码 | 权限 |
|---|---|---|---|
| 班长 | admin | admin-wangxu-demo | 录测、分档、配盒及第二人发车签名 |
| 操作工 | operator | operator-wangxu-demo | 登记、记录成对测次、封批、分档和配盒 |
| 教具领用人 | viewer | viewer-wangxu-demo | 查阅批次、音色档及发车结果 |

登录时向 `POST /auth/login` 提交用户名及密码。业务请求带返回的 Bearer JWT。体系支持更改环境变量中的 PostgreSQL 密码、JWT 密钥和三个演示账户密码，并可用 `SEED_DEMO=false` 关闭合成数据。首次运行演示默认填充 15 枚参考铃与 6 枚生产铃。

## 工坊交接剧本

1. 8:45 录音员在 `/bell-batches` 查阅参考批 `REF-TONE-09` 和生产批 `NORTH-LOT-18`。
2. 9:00 检查生产铃 `N-1-0` 的台架/走廊双测，其中台架比走廊高 14 dB。
3. 9:10 按 `POST /tone-runs` 提交两批，worker 按封存录测分到 3 档。
4. 9:20 从 `GET /tone-runs/{id}` 确认 `N-1-0` 与 `N-1-1` 同档。尝试混配 `N-3-0` 会收到 409。
5. 9:30 在 `POST /teaching-kits` 配装教具盒 `KIT-SPRING-07`。每枚铃只能占用一个盒位。
6. 9:45 班长核对后调用 `POST /teaching-kits/{code}/dispatch` 发车，领用人可查两个实物序列号。

批别和状态枚举见 `backend/migrations/010_bell_workshop.sql` 与 `backend/domain/intake_contracts.py`。盒内角色及状态约束见 `backend/migrations/030_kit_dispatch.sql` 与 `backend/domain/kits.py`。

## 换参考批（新旧档配对投票）

换到新的参考批重跑分档后，旧档号仍须可追溯。系统按下面的规矩决定是否换档：

1. 新分档运行完成后，向 `POST /band-switches` 提交生产批与新运行。同批每枚车铃为自己的（旧档, 新档）配对投一票。
2. 枚举三档一一对应的六种配法，取总票最高者；最高票并列，或胜出配法里有任何一对零票，则不换档（提案记为 `rejected`，票数仍可查）。
3. 票决通过后，逐只检查该生产批的**待发盒**（未签发）：任一盒按新档不再满足配盒规矩（异档、基频/延音差、距中心距离、新档缺铃），整批留旧档，提案记为 `blocked`，拦换盒及原因写入记录。
4. 无拦换时新档与待发盒在同一事务生效：待发盒整体迁到新运行，`active_grading` 指向新运行；已签盒保留原运行，继续按原档查阅。
5. 换档与装盒、签发共用生产批生效分档行锁，按事务办成的先后串行。`blocked` 提案中断后可用 `POST /band-switches/{id}/activate` 按原候选恢复，拦换解除后才会激活。
6. 换档生效后，装盒只接受当前生效分档（旧运行装盒返回 409）；已签盒仍查原档。

| 接口 | 用途 |
|---|---|
| `POST /band-switches` | 提交换参考批提案（operator/admin） |
| `POST /band-switches/{id}/activate` | 按原候选恢复/激活被拦换的提案 |
| `GET /band-switches/{id}` | 查提案、3×3 档票数矩阵与拦换盒 |
| `GET /bell-batches/{code}/band-switches` | 查某生产批的全部换档提案 |
| `GET /bell-batches/{code}/active-grading` | 查生产批当前生效分档 |

## 模型与运行栈

`backend/domain/kmeans_model.py` 对参考数据做 z-score 标准化，再以固定种子 117 运行三簇 K-means。按照簇中心基频由低到高定档。生产铃只用于推断，结果包括到中心的标准化欧氏距离。双位漏测、声压衰减不在 4–34 dB、位置间基频差大于 80 Hz 时无法封批。配盒另限制基频差 180 Hz、延音差 90 ms 和各自距中心 1.25。工作流只用于合成示例。

Nginx、FastAPI、Python worker、PostgreSQL 与 Redis 运行于 5 个 Compose 服务。API 直连端口 19423。PostgreSQL 端口 17923。业务 SQL 位于 `backend/migrations`，路由及模型位于 `backend/domain`，共用认证和 worker 位于 `backend/core`。本地 Python 3.11 可安装 `backend/requirements.txt`，由 backend 目录以 `uvicorn main:app` 启动，运行时需提供 DATABASE_URL、REDIS_URL、PROJECT_ID、JWT_SECRET。关闭栈可运行 `docker compose down`。使用 MIT 许可证。
