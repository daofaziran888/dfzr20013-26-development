/** 婚车调度、场地面审的现场操作元数据与动作参数表单。 */
import type { ModuleMeta } from './types'

export type DispatchAction = {
  action: string
  label: string
  hint: string
  fields: string[]
}

export type DispatchMeta = {
  /** 面板上方要解释的现场规则。 */
  notes: string[]
  actions: DispatchAction[]
  /** 列表里额外展示的泊位 / 凭单字段。 */
  extraFields?: string[]
}

export const DISPATCH_META: Record<string, DispatchMeta> = {
  transport: {
    notes: [
      "零名宾客的到场结果必须说明原因，按空趟登记，不计入完成接送人数。",
      "空趟后先用「空趟清场」释放泊位，下一辆要上客的车再凭泊位接续凭单领取。",
      "同一泊位同一时段只允许一辆车接客；有实际登车才可确认有效接送。",
      "迟到人员按接送关系编号找回原空趟和原路线，再安排下一趟合法乘车。",
    ],
    extraFields: ["泊位编号", "泊位占用时段", "泊位状态", "泊位接续凭单", "回执状态", "完成接送人数", "接送关系编号"],
    actions: [
      {
        action: "领取泊位",
        label: "领取泊位",
        hint: "填泊位编号、占用时段和上车名单；同一泊位同一时段只允许一辆车。",
        fields: ["泊位编号", "泊位占用时段", "泊位接续凭单", "名单"],
      },
      {
        action: "空趟回执",
        label: "登记空趟",
        hint: "实到人数填 0 时必须写明原因；空趟不增加完成接送人数。",
        fields: ["实到人数", "空趟原因"],
      },
      {
        action: "释放泊位",
        label: "空趟清场",
        hint: "空趟后释放泊位并退回凭单；同一回执号重发不会占住第二辆车。",
        fields: ["空趟回执编号"],
      },
      {
        action: "迟到重接",
        label: "迟到重接",
        hint: "按接送关系编号重排；迟到宾客默认取原名单里尚未接到的人。",
        fields: ["接送关系编号", "迟到宾客", "车辆安排", "泊位编号", "泊位占用时段"],
      },
      {
        action: "登车确认",
        label: "确认登车",
        hint: "有实际登车才可确认，登车名单计入完成接送人数。",
        fields: ["接到名单"],
      },
    ],
  },
  venue: {
    notes: [
      "场地面审签发泊位接续凭单，关联今天的接车入口和可用时段。",
      "调度队凭凭单进入现场接乘；凭单被车辆接续后不能再签发给另一辆车。",
    ],
    extraFields: ["泊位接续凭单", "凭单状态", "泊位编号", "接车入口", "可用时段", "关联车辆安排"],
    actions: [
      {
        action: "签发凭单",
        label: "签发泊位接续凭单",
        hint: "填接车入口和可用时段；凭单号留空时按登记编号自动生成。",
        fields: ["接车入口", "可用时段", "泊位编号", "凭单编号"],
      },
      {
        action: "释放凭单",
        label: "释放凭单",
        hint: "车辆空趟清场后可把凭单退回可用，供下一辆车接续。",
        fields: ["泊位接续凭单"],
      },
    ],
  },
}

export function dispatchMeta(key: string): DispatchMeta | null {
  return DISPATCH_META[key] ?? null
}

/** 动作按钮是否走的现场面板，而不是直接调通用状态机。 */
export function isDispatchAction(meta: ModuleMeta, action: string): boolean {
  return (DISPATCH_META[meta.key]?.actions ?? []).some((item) => item.action === action)
}
