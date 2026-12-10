"""Exercise the exact interpolation math used by the display, without display hardware."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class TransitionTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('c++'), 'native C++ compiler unavailable')
    def test_switch_cancel_shape_change_and_incremental_mouth(self):
        code = r'''
#include "face_transition.h"
#include <cassert>
struct Prim {
 int shape=1; uint16_t color=65535;
 int x=0,y=0,w=10,h=10,r=0,x1=0,y1=0,x2=0,y2=0;
 int text_size=1; char text[8]{};
};
struct Layer { unsigned count=0; Prim prims[16]; };
int main() {
 Layer a,b,shown,next;
 a.count=b.count=1; a.prims[0].x=0; b.prims[0].x=100;
 face_transition::layer(&a,b,0.f,shown); assert(shown.prims[0].x==0);
 face_transition::layer(&a,b,.4f,shown); assert(shown.prims[0].x==40);
 // An interruption captures shown, not the old target at x=100.
 next.count=1; next.prims[0].x=80; Layer snapshot=shown;
 face_transition::layer(&snapshot,next,0.f,shown); assert(shown.prims[0].x==40);
 face_transition::layer(&snapshot,next,.5f,shown); assert(shown.prims[0].x==60);
 face_transition::layer(&snapshot,next,1.f,shown); assert(shown.prims[0].x==80);
 // Missing eye/decoration layers in a mouth chunk retain the last visible face.
 Layer omitted;
 face_transition::layer(&snapshot,omitted,.9f,shown); assert(shown.prims[0].x==40);
 // Different primitive types disappear before the new geometry appears.
 b.prims[0].shape=2;
 face_transition::layer(&a,b,.25f,shown); assert(shown.prims[0].shape==1 && shown.prims[0].color!=65535);
 face_transition::layer(&a,b,.5f,shown); assert(shown.prims[0].color==0);
 face_transition::layer(&a,b,1.f,shown); assert(shown.prims[0].shape==2 && shown.prims[0].color==65535);
 // Extra outgoing slots fade out and are removed at the exact endpoint.
 a.count=2;
 face_transition::layer(&a,b,.5f,shown); assert(shown.count==2 && shown.prims[1].color!=65535);
 face_transition::layer(&a,b,1.f,shown); assert(shown.count==1);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'test.cpp').write_text(code)
            fw=Path(__file__).resolve().parents[1]/'firmware'
            subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-I'+str(fw),str(root/'test.cpp'),'-o',str(root/'test')],check=True)
            subprocess.run([str(root/'test')],check=True)

    @unittest.skipUnless(shutil.which('c++'), 'native C++ compiler unavailable')
    def test_rendered_eyes_follow_mouth_and_release_to_idle(self):
        fw = Path(__file__).resolve().parents[1] / 'firmware'
        display = (fw / 'display.cpp').read_text()

        def section(start, end):
            return display[display.index(start):display.index(end, display.index(start))]

        # Capture the coordinates passed to the graphics driver, and the actual
        # panel transfer window for a speech-only refresh.
        code = r'''
#include "pb_model.h"
#include "audio_lipsync.h"
#include "face_transition.h"
#include <algorithm>
#include <cassert>
#include <vector>
constexpr int kPbMaxTextChars=128,kPbMaxPrimsPerLayer=16,kLayerCount=6;
constexpr int DESKBOT_PB_COORD_W=284,DESKBOT_PB_COORD_H=240,DESKBOT_DISPLAY_CANVAS_X0=0;
constexpr int DESKBOT_DISPLAY_COLOR_BLACK=0,kFaceRegionWidth=160,kFaceRegionHeight=144;
''' + section('struct StoredPrim', 'static std::atomic<bool> s_assets_changed') + r'''
audio_lipsync::Frame frame;
audio_lipsync::Frame speaker_mouth_frame(){return frame;}
uint32_t millis(){static uint32_t ms=0;return ms+=33;}
''' + section('static bool update_mouth()', 'static bool ensure_stored_layer_pool') + r'''
int s_draw_origin_x=0,s_draw_origin_y=0;
std::vector<StoredPrim> drawn;
void draw_prim_unshifted(StoredPrim p){
  p.x+=s_draw_origin_x;p.y+=s_draw_origin_y;
  p.y1+=s_draw_origin_y;p.y2+=s_draw_origin_y;
  drawn.push_back(p);
}
''' + section('static void draw_prim(', 'static void report_mouth_push') + r'''
struct Target {
 uint16_t buffer[kFaceRegionWidth*kFaceRegionHeight]{};
 uint16_t* getBuffer(){return buffer;}
 void set_viewport(int,int){}
 void fillScreen(int){}
} canvas, region;
auto *s_canvas=&canvas, *s_mouth_canvas=&region, *s_draw_gfx=&canvas;
struct Panel {
 Bounds window;
 void startWrite(){} void endWrite(){} void writePixels(uint16_t*,int){}
 void setAddrWindow(int x,int y,int w,int h){window={x,y,x+w,y+h};}
} g_display;
void report_mouth_push(){} void pb_canvas_push(){s_mouth_dirty=false;}
''' + section('static void push_mouth_region()', '/* ── 队列') + r'''
int main() {
 StoredLayerPool pool{};
 s_layer_pool=&pool;
 auto put=[](StoredLayer& l, pb_anim_element_shape shape,int x,int y,int w,int h) {
   auto& p=l.prims[l.count++]; p.shape=shape;p.x=x;p.y=y;p.w=w;p.h=h;p.color=2047;
 };
 using S=pb_anim_element_shape;
 put(pool.mouth_closed,S::round_rect,148,147,56,30);
 put(pool.mouth_open,S::round_rect,147,133,60,58);
 auto& idle=pool.curr[int(pb_anim_element_layer::mouth)];
 put(idle,S::round_rect,148,146,56,28);
 put(idle,S::round_rect,152,156,48,8);idle.prims[1].color=0;
 put(pool.curr[3],S::ellipse_fill,104,97,11,11);
 put(pool.curr[4],S::line,0,0,0,0);
 auto& line=pool.curr[4].prims[0];line.x1=170;line.x2=190;line.y1=97;line.y2=98;
 put(pool.curr[5],S::circle,60,132,0,0);
 auto check=[&](int dy) {
   assert(drawn[drawn.size()-3].y==97+dy);
   assert(drawn[drawn.size()-2].y1==97+dy && drawn[drawn.size()-2].y2==98+dy);
   assert(drawn.back().y==132 && pool.shown[3].prims[0].y==97);
   drawn.clear();
 };
 draw_layers_sample(nullptr,pool.curr,1);check(0);
 // An authored, mouth-only keyframe retains the base eyes while lifting them.
 auto previous=pool;
 StoredLayer next[6]{};next[2]=pool.mouth_open;
 draw_layers_sample(previous.shown,next,1);check(-9);
 draw_layers_sample(nullptr,pool.curr,1);check(0);
 frame.active=true;frame.generation=1;frame.open=1;
 for (int i=0;i<40;++i){update_mouth();push_mouth_region();drawn.clear();}
 assert(s_drawn_eye_dy==-9);
 // Finishing an utterance restores the authored lip gap and repaints both
 // the old and the new eye positions in the same transfer.
 frame={};assert(update_mouth());push_mouth_region();check(0);
 assert(g_display.window.top<=97-11-9 && g_display.window.bottom>=174);
 assert(g_display.window.left<=93 && g_display.window.right>=204);
 assert(!s_mouth_dirty && !update_mouth());
 assert(visible_mouth().prims[1].h==8);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Arduino.h').write_text('#pragma once\n#include <cstddef>\n#include <cstdint>\n')
            (root / 'ArduinoJson.h').write_text('#pragma once\nclass JsonDocument;\n')
            (root / 'test.cpp').write_text(code)
            subprocess.run(['c++', '-std=c++17', '-I'+tmp, '-I'+str(fw),
                            str(root/'test.cpp'), '-o', str(root/'test')], check=True)
            subprocess.run([str(root/'test')], check=True)
