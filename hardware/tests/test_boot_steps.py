"""Exercise the actual ROM boot status transitions on a host."""
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_boot_steps():
    program = r"""
#include "boot_steps.h"
#include <cassert>
using namespace boot_steps;
using C = media_wire::Conversation;
using S = Status;
int main() {
  assert((connections(0,true,false,C::offline,false)==Steps{S::working,S::pending,S::pending}));
  for(int http : {-1,-2,401,500})
    assert((connections(http,true,false,C::offline,false)==Steps{S::error,S::skipped,S::skipped}));
  for(int http : {0,-3,408,504})
    assert((connections(http,true,false,C::offline,true)==Steps{S::timeout,S::skipped,S::skipped}));
  assert((connections(200,false,false,C::offline,false)==Steps{S::ok,S::error,S::skipped}));
  assert((connections(200,true,false,C::ready,true)==Steps{S::ok,S::timeout,S::skipped}));
  assert(connections(200,true,true,C::connecting,false).voice==S::working);
  assert(connections(200,true,true,C::connecting,true).voice==S::timeout);
  assert(connections(200,true,true,C::disabled,false).voice==S::off);
  assert(connections(200,true,true,C::error,false).voice==S::error);
  assert(connections(200,true,true,C::ready,false).voice==S::ok);
  assert(video(false,S::error,false,false)==S::off);
  assert(video(true,S::pending,false,false)==S::working);
  assert(video(true,S::ok,false,false)==S::working);
  assert(video(true,S::ok,false,true)==S::timeout);
  assert(video(true,S::error,true,false)==S::error);
  assert(video(true,S::ok,true,false)==S::ok);
  assert(!strcmp(label(S::timeout),"Timeout")&&!strcmp(label(S::ok),"OK"));
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "test"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-I"+str(ROOT/"firmware"),
                        "-I"+str(ROOT/".pio/libdeps/seeed_xiao_esp32s3/ArduinoJson/src"),
                        "-x", "c++","-", "-o", str(binary)],input=program,text=True,check=True)
        subprocess.run([str(binary)],check=True)
