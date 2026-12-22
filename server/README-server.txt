远控服务端（Windows）
================================

安装：运行 yuankong-server-setup-*.exe，下一步完成即可，不需要填写服务器地址、
域名或安装 Caddy/Nginx。安装程序会自动：
  1. 检测局域网 IP、尝试检测公网 IP；
  2. 生成只属于本部署的访问令牌、directory/relay 密钥、手机网关证书和 HTTPS 证书；
  3. 注册 Windows 服务 yuankong-server 并启动；
  4. 放行防火墙：中继 9450（TCP+UDP）、HTTPS 9443（TCP，供公网/手机）、
     配置 9085（TCP，仅本地子网）；
  5. 路由器支持 UPnP 时自动映射 9443/TCP、9450/TCP、9450/UDP，并检测公网 IP。

查看连接信息：
  以管理员身份运行安装目录下的 show-access-token.bat，会显示：
    局域网地址、公网地址、访问令牌、中继地址、网关指纹、HTTPS 指纹、
    公网映射状态，以及三种邀请码：
      - 局域网邀请码（桌面端）
      - 局域网 HTTPS 邀请码（手机同一 Wi-Fi）
      - 远程邀请码（非局域网/手机，包含地址+令牌+证书指纹）
  也可以直接打开数据目录里的 connect-info.txt / 连接信息.txt。

客户端：
  * 远控桌面端：设置 -> 自定义服务器，粘贴局域网或远程邀请码。
  * 远控手机端：设置 -> 自定义服务器，粘贴局域网 HTTPS 或远程邀请码。
  * 没有服务器、只在局域网使用时：客户端安装后直接局域网点对点连接，
    不需要配置服务器。

公网/路由器：
  * 同一局域网：填局域网地址能通即可，不需要公网。
  * 跨网络：服务端安装在有公网 IP 的主机，或在支持 UPnP 的路由器后面自动映射。
  * 路由器不支持 UPnP/无公网 IP（CGNAT）：需手工端口转发，或改用云服务器/公网中继。
  * 云服务器：本机防火墙自动开，但云厂商安全组还需放行 9443/TCP、9450/TCP+UDP。

配置文件和数据位于 C:\ProgramData\yuankong-server，默认只允许 SYSTEM 和
Administrators 访问。卸载默认保留该目录；--PurgeData 可彻底删除。
日志：
  以管理员运行安装目录下的 show-logs.bat 可直接查看最近安装日志和运行日志。
  完整日志：
  C:\ProgramData\yuankong-server\install.log
  C:\ProgramData\yuankong-server\server-stdout.log
