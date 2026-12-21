import unittest
from unittest.mock import patch
import input_server as s
from warm_input import InputRoute

class SameOutputMode(unittest.TestCase):
    def test_held_connection_uses_live_monitor_rect(self):
        source=[(-1920, 0, 1920, 1080)]
        moves=[]
        def enumerate_outputs(*args):
            if args: args[0].append((123,'DISPLAY_TEST'))
            return source.copy()
        def record(line,state):
            if line.startswith('p '):
                x,y,w,h=state['_rect']; a,b=map(int,line.split()[1:]); moves.append((x+a*(w-1)//10000,y+b*(h-1)//10000))
        st={}
        with patch.dict(s._OUTPUT_CACHE,{'list':None},clear=True), patch.object(s,'_dxgi_all_outputs',enumerate_outputs), patch.object(s,'_monitor_rect',lambda *_:source[0],create=True):
            route=InputRoute(lambda:0,s.output_rect,record,lambda _:None)
            route('p 10000 10000',st)
            source[0]=(-3840, 0, 3840, 2160)
            route('b 0 d',st)  # no move between mode change and click
            route('p 5000 5000',st)
            source[0]=(-1920, 0, 1920,1080)
            route('p 10000 10000',st)
        self.assertEqual(moves,[(-1,1079),(-1,2159),(-1921,1079),(-1,1079)])

if __name__=='__main__': unittest.main()
