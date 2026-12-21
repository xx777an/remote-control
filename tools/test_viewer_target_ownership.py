"""Exercise the viewer's target-cache lambda with counted COM stand-ins (no GPU required)."""
from pathlib import Path
import os
import subprocess
import tempfile

SRC = Path(__file__).resolve().parents[1] / 'spikes/005-video/cpp/vpldec/main_ff.cpp'
CXX = Path('C:/Program Files/Windhawk/Compiler/bin/clang++.exe')


def test_target_cache_does_not_orphan_views_when_source_format_changes():
    s = SRC.read_text(encoding='utf-8')
    com = s[s.index('template <typename T>\nstruct Com'):].split('\n};', 1)[0] + '\n};'
    target = s[s.index('    auto ensure_target ='):].split('\n    };', 1)[0] + '\n    };'
    code = r'''#include <cstdio>
#include <algorithm>
using UINT=unsigned; using HRESULT=long;
#undef __uuidof
#define __uuidof(x) 0
#define FAILED(x) ((x)<0)
struct Ref { inline static int live=0; Ref(){++live;} void Release(){--live;delete this;} };
using ID3D11Texture2D=Ref;
struct Device { long CreateRenderTargetView(Ref*, void*,Ref** target){*target=new Ref;return 0;} };
struct Chain { long GetBuffer(UINT,int,void** target){*target=new Ref;return 0;} };
''' + com + r'''
int main(){
 Device device,*dev=&device; Chain chain,*sc=&chain;
 Com<Ref> rtv[4],ovs[4];
 auto make_output_view=[](Ref*,Com<Ref>& out){out.p=new Ref;return 0;};
''' + target + r'''
 for(int gen=0; gen<3; ++gen){
    for(auto& view:ovs) view.reset(); // video processor enumerator changed
    for(UINT idx:{0u,1u}) if(!ensure_target(idx))return 2;
 }
 for(auto& r:rtv)r.reset();for(auto& o:ovs)o.reset();
 std::printf("unreleased target resources before resize: %d\n",Ref::live);
 return Ref::live!=0;
}
'''
    scratch = Path(os.environ['LOCALAPPDATA'])/'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        cpp = Path(tmp)/'test.cpp'; exe=Path(tmp)/'test.exe'; cpp.write_text(code, encoding='utf-8')
        subprocess.run([str(CXX),'-std=c++20','-static',str(cpp),'-o',str(exe)],check=True)
        subprocess.run([str(exe)],check=True)

if __name__=='__main__':
    test_target_cache_does_not_orphan_views_when_source_format_changes()
