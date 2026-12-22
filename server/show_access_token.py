"""Print the local server connection info and invite codes (run locally as admin)."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
try:
    import rtc_server_net as net
except Exception:
    net = None


def build_info(cfg):
    lan_url = str(cfg.get('lan_url') or '').rstrip('/')
    public_url = str(cfg.get('public_url') or '').rstrip('/')
    token = str(cfg.get('access_token') or '')
    https_fp = str(cfg.get('https_fp') or '').lower()
    relay = [str(x) for x in (cfg.get('relay_endpoints') or ([cfg.get('relay_public')] if cfg.get('relay_public') else [])) if x]
    lan_invite = ''
    lan_https_invite = ''
    wan_invite = ''
    lan_ip = str(cfg.get('lan_ip') or '')
    https_port = int(cfg.get('https_port') or 0)
    lan_https_url = 'https://%s:%d' % (lan_ip, https_port) if lan_ip and https_port else ''
    if net is not None:
        if lan_url:
            lan_invite = net.encode_invite(lan_url, token, '')
        if lan_https_url and https_fp:
            lan_https_invite = net.encode_invite(lan_https_url, token, https_fp)
        if public_url:
            fp = https_fp if public_url.startswith('https://') else ''
            wan_invite = net.encode_invite(public_url, token, fp)
    status = str(cfg.get('nat_status') or 'manual')
    warning = ''
    if status == 'cgnat':
        warning = '路由器/运营商给的是内网或共享地址（CGNAT），外网无法直接连入；请改用有公网 IP 的网络、IPv6、云服务器或公网中继。'
    elif public_url and status != 'upnp':
        warning = '未检测到自动 UPnP 端口映射。跨公网使用前需要在路由器上把公网端口转发到本机：TCP %d、TCP %d、UDP %d，或改用云服务器/公网中继。' % (
            https_port or 9443, int(cfg.get('relay_port') or 9450), int(cfg.get('relay_port') or 9450))
    return {
        'name': str(cfg.get('name') or '远控服务端'),
        'lan_url': lan_url,
        'lan_https_url': lan_https_url,
        'public_url': public_url,
        'access_token': token,
        'relay': relay,
        'gateway_fp': str(cfg.get('gateway_fp') or ''),
        'https_fp': https_fp,
        'nat_status': status,
        'warning': warning,
        'lan_invite': lan_invite,
        'lan_https_invite': lan_https_invite,
        'wan_invite': wan_invite,
        'lan_ip': lan_ip,
        'public_ip': str(cfg.get('public_ip') or ''),
        'config_port': int(cfg.get('config_port') or 9085),
        'https_port': https_port,
        'relay_port': int(cfg.get('relay_port') or 9450),
        'admin_port': int(cfg.get('admin_port') or 9096),
    }


def build(cfg):
    info = build_info(cfg)
    lines = []
    lines.append('远控服务端连接信息')
    lines.append('================================')
    lines.append('')
    lines.append('局域网地址: ' + (info['lan_url'] or '(未检测到局域网地址)'))
    lines.append('公网地址: ' + (info['public_url'] or '(未检测到公网地址)'))
    lines.append('访问令牌: ' + info['access_token'])
    lines.append('中继地址: ' + ', '.join(info['relay']))
    lines.append('网关指纹: ' + info['gateway_fp'])
    lines.append('HTTPS 指纹: ' + info['https_fp'])
    lines.append('公网映射状态: ' + info['nat_status'])
    if info['warning']:
        lines.append('')
        lines.append('注意：' + info['warning'])
    lines.append('')
    lines.append('局域网邀请码（同一 Wi-Fi/局域网，桌面端可以直接粘贴）:')
    lines.append(info['lan_invite'] or '(无)')
    lines.append('')
    lines.append('局域网 HTTPS 邀请码（手机在同一 Wi-Fi 下可直接粘贴）:')
    lines.append(info['lan_https_invite'] or '(无)')
    lines.append('')
    lines.append('远程邀请码（非局域网或手机端，包含地址、令牌、HTTPS 证书指纹）:')
    lines.append(info['wan_invite'] or '(无)')
    lines.append('')
    lines.append('远控：设置 -> 自定义服务器，粘贴上面的邀请码。')
    lines.append('远控手机端：设置 -> 自定义服务器，粘贴远程邀请码。')
    return '\n'.join(lines) + '\n'

def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    write_dir = ''
    if '--write-out' in sys.argv[1:]:
        idx = sys.argv.index('--write-out')
        if idx + 1 < len(sys.argv):
            write_dir = sys.argv[idx + 1]
            if write_dir in args:
                args.remove(write_dir)
    cfg_path = Path(args[0] if args else os.path.join(
        os.environ.get('ProgramData', r'C:\ProgramData'), 'yuankong-server', 'server.json'))
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    text = build(cfg)
    print(text, end='')
    if write_dir:
        out = Path(write_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / '连接信息.txt').write_text(text, encoding='utf-8-sig')
        (out / 'connect-info.txt').write_text(text, encoding='utf-8-sig')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
