# 婚庆策划执行平台

策划师、新人、供应商三方协作完成婚礼方案的提案设计、预算审核、流程编排和现场执行调度，确保每个环节按时落地。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 婚礼方案 | `proposal` | 方案书 | 婚礼主题、场地类型、宾客规模 |
| 场地面审 | `venue` | 场地记录 | 场地名称、可用档期、容纳人数 |
| 供应商报价 | `vendor_quote` | 报价单 | 供应商名称、服务品类、单价明细 |
| 流程彩排 | `runway` | 彩排记录 | 彩排日期、参与人员、环节时长 |
| 费用管控 | `cost_control` | 支出记录 | 费用项目、预算额度、实际支出 |
| 宾客名册 | `guest_list` | 宾客信息 | 宾客姓名、关系分类、席位安排 |
| 仪式流程 | `ceremony_flow` | 流程环节 | 环节名称、预定时间、负责人选 |
| 餐饮桌次 | `catering` | 宴席方案 | 菜单套餐、桌数安排、忌口清单 |
| 布置工程 | `decoration` | 布置方案 | 设计效果、材料清单、搭建日期 |
| 礼服试穿 | `dress_fitting` | 试穿记录 | 礼服款式、尺码修改、试穿日期 |
| 妆发造型 | `makeup` | 造型方案 | 化妆师、发型设计、试妆日期 |
| 摄影录像 | `photo_video` | 拍摄计划 | 摄影师、拍摄清单、取景地点 |
| 演出节目 | `entertainment` | 节目单 | 节目类型、表演时长、演员名单 |
| 婚车调度 | `transport` | 车辆安排 | 车辆型号、司机安排、接送路线；现场泊位、空趟回执、重接 |
| 应急预案 | `emergency` | 应急方案 | 风险场景、备选方案、联系人 |
| 排期统筹 | `rehearsal_schedule` | 时间节点 | 任务名称、开始时间、截止时间 |
| 合同管理 | `contract` | 服务合同 | 签约方、服务内容、合同金额 |
| 善后收尾 | `post_wedding` | 收尾记录 | 归还事项、结算金额、完成日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 现场接乘（婚车调度 + 场地面审）

场地记录负责签发**泊位接续凭单**，凭单绑定接车入口、可用时段和泊位；
车辆安排负责领取泊位、上报到场结果，空趟后释放泊位供下一辆车接续。
两个模块共用的凭单和占用核验在 `app/services/berth.py`。

动作接口：`POST /api/{module}/{id}/actions`，body 里的动作参数可放在
`values`、`params`、`fields` 或直接平铺在顶层，四种写法等价。

| 动作 | 适用模块 | 说明 |
| --- | --- | --- |
| `领取泊位` | transport | 需要泊位编号、泊位占用时段、名单；同泊位同时段只允许一辆车 |
| `空趟回执` | transport | `实到人数: 0` 时必须给 `空趟原因`；完成接送人数记 0 |
| `释放泊位` | transport | 空趟后清场，凭单退回可用；`空趟回执编号` 重发不会占住第二辆车 |
| `登车确认` | transport | 有实际登车才可确认，名单计入完成接送人数；旧空趟不能直接改记 |
| `迟到重接` | transport | 按 `接送关系编号` 找回原空趟和原路线，必要时另立一趟，旧空趟保留 |
| `签发凭单` | venue | 填接车入口、可用时段、泊位编号；留空凭单号时自动生成 |
| `释放凭单` | venue | 退回未被接续的凭单 |

查询接口：

- `GET /api/transport/berths`：当前占用泊位看板（同泊位同时段只应出现一辆车）。
- `GET /api/transport/relations/{接送关系编号}`：原接送关系、空趟、已完成 / 待重接名单。
- `GET /api/venue/vouchers`：已签发凭单及当前使用车辆。

几条硬约束：

- 零名宾客的到场结果必须说明原因，按空趟登记，不计完成接送人数。
- 同一泊位同一时段只允许一辆车接客；领取和释放都在同一个写事务里核验。
- 空趟清场重发是幂等的，不会让两辆车同时占住一个泊位。
- 有实际登车才能记新的有效接送；旧空趟不能冒作已完成，只能按原关系重接。
- 重接后的返程安排会写入新的车辆安排记录，旧空趟保持原样可查。
