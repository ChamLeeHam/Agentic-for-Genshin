# QQ群米游社面板与公网验证

当前模块已经支持本地部署与模拟接口验证；没有现成域名时，先保持软件中的“启用已部署的公网验证入口”关闭。公网联通、QQ 私聊授权和真实米游社验证码仍需部署后实测。

## 成员怎么使用

1. 群管理员在软件中允许该群，保持机器人运行；QQ 后台需要已开通机器人私聊及群消息能力。
2. 群友按原有流程发送 `@机器人 绑定`，在私聊扫码，再回原群发送 `@机器人 确认绑定 自己的UID`。
3. 群内发送 `@机器人 授权米游社面板`。私聊发送回复中的 `米游社授权 配对码`，用同一个米游社账号扫码确认。群码有效 5 分钟，扫码窗口约 3 分钟。
4. 回原群发送 `@机器人 米游社角色` 获取角色列表；发送 `@机器人 米游社面板 丝柯克` 返回该角色图片，展示实际装备武器、圣遗物、命座、天赋及参考评分。多个绑定 UID 时在指令末尾补上自己的 UID。
5. 缓存存在时直接读取，发送 `@机器人 更新米游社面板` 才重新获取全部角色。首次没有缓存也会获取，详情每批最多 20 个。
6. 如需验证码，按群回复在私聊发送 `米游社验证 配对码`，打开 HTTPS 链接亲自完成，再回原群重新发送查询。链接 5 分钟有效，只允许提交一次，不自动重复提交或循环查询。

各成员使用独立授权与缓存。群友无需在聊天中发送 Cookie、Token、密码或验证码字符串。该功能不提供任意他人 UID 查询，也不推断未装备专武的拥有情况。

## Windows Server 准备

使用一台有公网地址的 Windows Server，机器人和 Caddy 在同一台服务器运行。准备独立域名，例如 `verify.example.com`，将 A/AAAA 记录指向这台服务器；开放公网 TCP 80 与 443，检查云安全组与 Windows 防火墙。Caddy 会为配置的公网域名申请和续期 HTTPS 证书，具体条件见 [Caddy Automatic HTTPS](https://caddyserver.com/docs/automatic-https)。

通过现有部署仓库拉取包含本功能的源码版本，或在服务器完整解压对应运行包到 `D:\Apps\原神小助手`。不要只部署 HTML：验证码生成、提交以及成员绑定校验都依赖正在运行的机器人进程。现有无界面机器人入口同样复用 `QQBot`，可读取相同数据目录内的验证配置。

Windows DPAPI 授权绑定 Windows 账户与电脑。不要把本机 `.bin` 登录文件直接当作服务器配置复制；在服务器使用将来实际运行程序的 Windows 账户，让群友重新绑定和授权。使用任务计划或服务运行时也保持同一 Windows 账户和数据目录。

## 配置 HTTPS 反向代理

1. 从 [Caddy 官方网站](https://caddyserver.com/download) 获取 Windows 可执行文件，放在 `D:\Apps\Caddy\caddy.exe`。本说明不自动安装软件或更改服务器防火墙。
2. 复制 [Caddyfile.example](../deploy/miyoushe-panel/Caddyfile.example) 到 `D:\Apps\Caddy\Caddyfile`，把 `verify.example.com` 改为真实域名；若修改本机端口，要与软件设置一致。
3. 在服务器 PowerShell 中检查并启动配置：

```powershell
Set-Location 'D:\Apps\Caddy'
$env:XDG_DATA_HOME = 'D:\Apps\Caddy\data'
$env:XDG_CONFIG_HOME = 'D:\Apps\Caddy\config'
.\caddy.exe validate --config .\Caddyfile --adapter caddyfile
.\caddy.exe run --config .\Caddyfile --adapter caddyfile
```

实际后台运行应使用现有服务器进程管理方式，并设置这些 D 盘目录。模板只代理 `/mys-panel/*`，其他路径返回 404。不要改成 `handle_path`，它会剥掉路径前缀，破坏验证码路由；不要开启包含完整验证码 URL 的访问日志。[Caddy handle 说明](https://caddyserver.com/docs/caddyfile/directives/handle)，[reverse_proxy 说明](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)。

4. 在软件“QQ群机器人 → 米游社群面板 · 公网验证”填写：

| 配置 | 示例 |
| --- | --- |
| 公网 HTTPS 验证域名 | `https://verify.example.com`，不带路径、查询参数或密钥 |
| 本机反向代理端口 | `18731` |
| 启用入口 | 配置完成后勾选 |

先停止机器人，保存验证配置，再启动机器人。设置文件为数据目录下的 `QQ群机器人/公网面板验证.json`，仅包含域名、端口、开关。无界面部署也可在机器人停机时写入：

```json
{"origin":"https://verify.example.com","port":18731,"enabled":true}
```

服务固定监听 `127.0.0.1:18731`。不要向公网开放 18731，也不要单独公开临时页面的随机本机端口。Caddy 保留域名 Host、设置 HTTPS 转发头，并移除浏览器 Cookie 与 Authorization；程序只接受当前注册的随机路由及正确 HTTPS 来源。页面只获得公开验证码配置，不获得米游社登录凭据或角色缓存。

## 部署后验证

- 打开域名根路径返回 404 是预期行为；它说明 HTTPS 可访问，不代表米游社或机器人授权已通过。
- 软件中“本机验证入口已启动”只说明本机监听成功，不保证公网反向代理可用。
- 用一个测试成员完成绑定、私聊查询授权、角色查询；如触发验证码，使用手机移动网络打开私聊链接验证公网访问，再回群重新查询。
- 用第二个成员重复查询，检查返回图片 @ 各自发起人、角色与 UID 正确。第一人的验证码链接不能读取第二人的数据。
- 停止机器人、解除绑定、禁用群或等待过期后，旧链接应不再可用。验证失败重新发起查询，不复用过期链接。

首次大量角色查询可能需要一些时间；更新失败保留已有缓存，并说明不完整或需要验证。每次查询只返回角色列表或指定角色图片，不一次发送全部角色的上百张图片。暂未支持在这个公网页面完成首次米游社扫码登录，扫码仍在机器人私聊中进行。
