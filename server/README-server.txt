远控服务端（Windows）
================================

安装：运行 yuankong-server-setup-*.exe，填写客户端可访问的地址：
  * 同一局域网内可直接填 http://本机IP:9085；
  * 公网/跨网络使用请填 https://你的域名:端口，并先用 Caddy/Nginx 把
    HTTPS 反代到 127.0.0.1:9085（手机客户端必须使用 HTTPS）。
安装程序会：
  1. 安装目录服务、中继服务、账号服务和 /rtc-config 配置接口（内部端口
     9082/9450/9084/9085，由 rtc_server.py 单进程托管）；
  2. 生成仅属于本部署的 directory/relay 密钥和手机网关证书；
  3. 注册 Windows 服务 yuankong-server，放行中继端口 9450（TCP+UDP），
     并从本地子网放行配置端口 9085（TCP，供同一局域网客户端读取配置）。

公网 HTTPS：
  * 用 Caddy/Nginx 把 https://你的域名:9444 反代到 127.0.0.1:9085；
    Caddy 示例见 Caddyfile.example。
  * 把公网 9450 端口（TCP 和 UDP）转发/放行到本机 9450。
  * Windows 客户端在局域网内可直接填 http://服务器IP:9085（仅局域网）。

查看访问令牌：
  以管理员身份运行安装目录下的 show-access-token.bat，会显示：
    服务器地址、访问令牌、中继地址、网关指纹。
  把「服务器地址 + 访问令牌」填到远控桌面端「设置 → 自定义服务器」
  和远控手机端「设置 → 自定义服务器」即可。

配置文件和数据位于 C:\ProgramData\yuankong-server，默认只允许 SYSTEM 和
Administrators 访问。卸载默认保留该目录；如需彻底删除请使用
uninstall_server.ps1 -PurgeData。

日志：
  C:\ProgramData\yuankong-server\install.log
  C:\ProgramData\yuankong-server\server-stdout.log
