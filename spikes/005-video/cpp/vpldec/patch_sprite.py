"""Make the local cursor sprite obviously visible (solid red) and count its draws."""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main.cpp')
s = p.read_text(encoding='utf-8')

# 1. solid colour instead of the textured arrow: proves the sprite pipeline works
old_ps = '"float4 PSMain(VSOut i) : SV_Target { return tex.Sample(s, i.uv); }'
new_ps = '"float4 PSMain(VSOut i) : SV_Target { float4 c = tex.Sample(s, i.uv); return float4(1, 0, 0, 1); }'
if old_ps in s:
    s = s.replace(old_ps, new_ps, 1)
    print('pixel shader -> solid red')

# 2. count draws so "invisible cursor" can be told apart from "block not entered"
if 'g_sprite_draws' not in s:
    s = s.replace("static bool g_sprite_ok = false;",
                  "static bool g_sprite_ok = false;\nstatic long long g_sprite_draws = 0;", 1)
    s = s.replace("""                ctx->Draw(6, 0);""",
                  """                ctx->Draw(6, 0);
                g_sprite_draws++;""", 1)
    print('draw counter added')

p.write_text(s, encoding='utf-8')
