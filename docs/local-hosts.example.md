# 现场地址对照（模板）

复制为 `docs/local-hosts.md` 后填入真实值。`local-hosts.md` 已加入 `.gitignore`，勿提交。

## 网络与主机

| 占位符 | 角色 | 真实值 |
|--------|------|--------|
| `<PF_SENSE>` | pfSense 主干侧 / DNAT 入口 | |
| `<L3_NET>` | 公司主干网段 | |
| `<AGENT_HOST>` | DMZ 上的 CornerstoneAgent 主机 | |
| `<DMZ_GW>` | pfSense DMZ 网关 | |
| `<DMZ_NET>` | Agent 所在网段 | |
| `<L1_GW>` | 工控网接口 | |
| `<L1_NET>` | 工控网段 | |
| `<L1_HOST>` | 工控网主机（泛指） | |
| `<L2_IF>` | pfSense L2 接口 | |
| `<L2_NET>` | L2 网段 | |
| `<HTTP_PROXY>` | 公司 HTTP 代理 | |
| `<UPDATE_NAS>` | 群晖更新源 | |
| `<JHFS_IP>` | JHFS | |
| `<GC6_IP>` … `<GO9_IP>` | 各仪器 Bridge | |
| `<ZHIBAO_HOST>` | 智宝门户 | |
| `<QWENPAW_HOST>` | QwenPaw 实例机 | |
| `<LAB_FTP_HOST>` | 实验室备份 FTP（工控侧） | |
| `<LAB_FTP_BACKBONE>` | 实验室备份 FTP（主干侧） | |
| `<LAB_FTP_USER>` | 实验室备份 FTP 用户 | |
| `<LAB_FTP_PASS>` | 实验室备份 FTP 密码 | |
| `<INSTRUMENT_USER>` | 仪器远程账号 | |
| `<INSTRUMENT_PASSWORD>` | 仪器远程密码 | |
| `<UPDATE_NAS_USER>` | 群晖更新账号 | |
| `<UPDATE_NAS_PASS>` | 群晖更新密码 | |
| `<COMPAC_INSTRUMENT_IP>` | Compac 工具默认仪器地址 | |
| `<ARMS_HOST>` | Compac 工具默认 ARMS 地址 | |
| `<AREA2030_FTP>` | 2030 区域 FTP | |
| `<LOCAL_DEV_HOST>` | 本机开发反代地址 | |
| `<LAB1_L1_PREFIX>` | 一炼钢 L1 网段前缀 | |
| `<OES_INTERNAL_PREFIX>` | 光谱仪内部网段前缀 | |
| `<OES_SPARE_PREFIX>` | 光谱仪备件网段前缀 | |
| `<SWITCH_USER>` | 交换机默认用户 | |
| `<SWITCH_PASS>` | 交换机默认密码 | |
| `<SWITCH_ADMIN_PASS>` | 交换机管理密码 | |
| `<NAS_SHARE_TOKEN>` | 日历附件分享令牌 | |
