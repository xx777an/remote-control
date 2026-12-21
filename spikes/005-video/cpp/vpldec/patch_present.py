import pathlib

p = pathlib.Path('main_mf.cpp')
s = p.read_text(encoding='utf-8')

start = s.index("        bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty);")
brace = s.index("if (want_present) {", start) + len("if (want_present) {")
else_marker = "        } else {\n            wait_idle++;"
end = s.index(else_marker)

body = s[brace:end]            # present path, still indented for the old if-block
tail_end = s.index("        }\n", s.index("Sleep(1);", end)) + len("        }\n")

lam = "    // Presenting is a callable: one present per decoded picture instead of one per batch.\n"
lam += "    auto present_now = [&]() {\n"
lam += "        if (!latest_tex) return;\n"
body = body.replace("break;", "return;")   # cannot break out of a lambda
lam += body
lam += "    };\n\n"

# drop the original present block, remember where the loop starts
cstart = s.rindex("        // 2. present when there is something new", 0, start)
rest = s[:cstart] + "        if (!o.nopresent && (new_video || g_mouse_dirty)) present_now();\n" + \
       "        else if (fed == 0) {   // truly idle: wait for the reader, never spin\n" + \
       "            wait_idle++;\n            Sleep(1);\n        }\n" + s[tail_end:]

loop_at = rest.index("    while (!g_quit) {")
rest = rest[:loop_at] + lam + rest[loop_at:]

# present right after each decoded picture
# present inline, once per decoded picture: the presentation rate is the frame rate
rest = rest.replace('''                        decoded++;
                        new_video = true;''',
'''                        decoded++;
                        new_video = true;
                        if (!o.nopresent) present_now();''')

p.write_text(rest, encoding='utf-8')
print('present extracted,', len(rest), 'bytes')
