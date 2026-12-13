#!/usr/bin/env python3
"""Unit test for expose-content-io-asyncify.py and its Asyncify doReadv patch."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "expose-content-io-asyncify.py"

FIXTURE_JS = """\
var ABORT=false;
var HEAP8=new Int8Array(4096);
var HEAPU8=new Uint8Array(HEAP8.buffer);
var HEAPU32=new Uint32Array(HEAP8.buffer);
var Module={};
var MainLoop={func:()=>{},resumed:0,paused:0,pause(){this.paused++},resume(){this.resumed++}};
var _malloc=()=>16;
var _free=()=>{};
var _asyncify_start_unwind=()=>{};
var _asyncify_stop_unwind=()=>{};
var _asyncify_start_rewind=()=>{};
var _asyncify_stop_rewind=()=>{};
var runAndAbortIfError=fn=>fn();
var callUserCallback=fn=>fn();
var abort=msg=>{throw new Error(msg)};
var FS={
  isClosed:()=>false,
  isDir:()=>false,
  read(stream,buffer,offset,length,position){
    var seeking=typeof position!="undefined";
    if(!seeking){position=stream.position}
    var bytesRead=stream.stream_ops.read(stream,buffer,offset,length,position);
    if(!seeking)stream.position+=bytesRead;
    return bytesRead
  }
};
var doReadv=(stream,iov,iovcnt,offset)=>{var ret=0;for(var i=0;i<iovcnt;i++){var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;var curr=FS.read(stream,HEAP8,ptr,len,offset);if(curr<0)return-1;ret+=curr;if(curr<len)break;if(typeof offset!="undefined"){offset+=curr}}return ret};
var Asyncify={instrumentWasmImports(imports){var importPattern=/^(fd_read|invoke_.*|__asyncjs__.*)$/;return importPattern},State:{Normal:0,Unwinding:1,Rewinding:2,Disabled:3},state:0,StackSize:65536,currData:null,handleSleepReturnValue:0,asyncPromiseHandlers:null,sleepCallbacks:[],whenDone(){return new Promise((resolve,reject)=>{Asyncify.asyncPromiseHandlers={resolve,reject}})},allocateData(){return 16},doRewind(){return Module._onRewind()},handleSleep(startAsync){if(ABORT)return;if(Asyncify.state===Asyncify.State.Normal){var reachedCallback=false;var reachedAfterCallback=false;startAsync((handleSleepReturnValue=0)=>{if(ABORT)return;Asyncify.handleSleepReturnValue=handleSleepReturnValue;reachedCallback=true;if(!reachedAfterCallback){return}Asyncify.state=Asyncify.State.Rewinding;runAndAbortIfError(()=>_asyncify_start_rewind(Asyncify.currData));if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.resume()}var asyncWasmReturnValue,isError=false;try{asyncWasmReturnValue=Asyncify.doRewind(Asyncify.currData)}catch(err){asyncWasmReturnValue=err;isError=true}var handled=false;if(!Asyncify.currData){var asyncPromiseHandlers=Asyncify.asyncPromiseHandlers;if(asyncPromiseHandlers){Asyncify.asyncPromiseHandlers=null;(isError?asyncPromiseHandlers.reject:asyncPromiseHandlers.resolve)(asyncWasmReturnValue);handled=true}}if(isError&&!handled){throw asyncWasmReturnValue}});reachedAfterCallback=true;if(!reachedCallback){Asyncify.state=Asyncify.State.Unwinding;Asyncify.currData=Asyncify.allocateData();if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.pause()}runAndAbortIfError(()=>_asyncify_start_unwind(Asyncify.currData))}}else if(Asyncify.state===Asyncify.State.Rewinding){Asyncify.state=Asyncify.State.Normal;runAndAbortIfError(_asyncify_stop_rewind);_free(Asyncify.currData);Asyncify.currData=null;Asyncify.sleepCallbacks.forEach(callUserCallback)}else{abort(`invalid state: ${Asyncify.state}`)}return Asyncify.handleSleepReturnValue}};
"""

NODE_DRIVER = """\
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const code = fs.readFileSync(process.argv[2], "utf8");
const ctx = {
  console,
  Promise,
  Error,
  Int8Array,
  Uint8Array,
  Uint32Array,
  setTimeout,
};
vm.createContext(ctx);
vm.runInContext(code, ctx);

const { Module, Asyncify, MainLoop, HEAPU8, HEAPU32, doReadv } = ctx;

// 1. Exposure checks
assert.strictEqual(Module.retromContentIOAsyncify(), Asyncify);
assert.strictEqual(typeof Module.retromWhenAsyncifyDone, "function");

const fileBytes = new Uint8Array(512);
for (let i = 0; i < fileBytes.length; i++) fileBytes[i] = (i * 37 + 11) & 0xff;

function makeStream(cachedPredicate, failAtPos = -1) {
  const pending = [];
  const stream = {
    position: 0,
    node: { mode: 32768 },
    stream_ops: {
      read(_stream, buffer, offset, length, position) {
        const count = Math.min(length, Math.max(0, fileBytes.length - position));
        if (count === 0) return 0;
        if (Asyncify.state === Asyncify.State.Rewinding) {
          return Asyncify.handleSleep(() => {});
        }
        if (cachedPredicate(position, count)) {
          buffer.set(fileBytes.subarray(position, position + count), offset);
          return count;
        }
        return Asyncify.handleSleep(wake => {
          pending.push(() => {
            if (position === failAtPos) {
              wake(-1);
              return;
            }
            buffer.set(fileBytes.subarray(position, position + count), offset);
            wake(count);
          });
        });
      },
    },
  };
  return { stream, pending };
}

function writeIovecs(base, specs) {
  for (let i = 0; i < specs.length; i++) {
    HEAPU32[(base + i * 8) >> 2] = specs[i].ptr;
    HEAPU32[(base + i * 8 + 4) >> 2] = specs[i].len;
  }
}

function runFdRead(stream, pending, iovBase, specs, offset) {
  writeIovecs(iovBase, specs);
  let finalRet = null;
  const invoke = () => {
    const r = doReadv(stream, iovBase, specs.length, offset);
    if (Asyncify.state === Asyncify.State.Unwinding) {
      Asyncify.state = Asyncify.State.Normal;
      return undefined;
    }
    finalRet = r;
    return r;
  };
  Module._onRewind = invoke;
  invoke();
  let steps = 0;
  while (pending.length > 0) {
    steps++;
    assert(steps < 16, "too many unwind steps");
    const next = pending.shift();
    next();
  }
  assert.strictEqual(Asyncify.currData, null);
  return { ret: finalRet, unwinds: steps };
}

(async () => {
  // retromWhenAsyncifyDone resolves immediately when idle
  await Module.retromWhenAsyncifyDone();

  // Case 1 (Bug #1): two consecutive async single-iovec reads without seeking.
  // Before our fix, read #2 saw stale handleSleepReturnValue from read #1 and
  // double-advanced stream.position.
  {
    const { stream, pending } = makeStream(() => false);
    const r1 = runFdRead(stream, pending, 64, [{ ptr: 256, len: 32 }]);
    assert.strictEqual(r1.ret, 32);
    assert.strictEqual(r1.unwinds, 1);
    assert.strictEqual(stream.position, 32);
    assert.deepStrictEqual(HEAPU8.slice(256, 288), fileBytes.slice(0, 32));

    const r2 = runFdRead(stream, pending, 64, [{ ptr: 320, len: 48 }]);
    assert.strictEqual(r2.ret, 48);
    assert.strictEqual(r2.unwinds, 1);
    assert.strictEqual(stream.position, 80);
    assert.deepStrictEqual(HEAPU8.slice(320, 368), fileBytes.slice(32, 80));
  }

  // Case 2 (Bug #2): musl __stdio_read iovcnt=2 where iov[0] is sync cache hit
  // and iov[1] is async cache miss.
  {
    const { stream, pending } = makeStream(pos => pos < 40);
    const r = runFdRead(stream, pending, 64, [
      { ptr: 512, len: 40 },
      { ptr: 600, len: 64 },
    ]);
    assert.strictEqual(r.ret, 104);
    assert.strictEqual(r.unwinds, 1);
    assert.strictEqual(stream.position, 104);
    assert.deepStrictEqual(HEAPU8.slice(512, 552), fileBytes.slice(0, 40));
    assert.deepStrictEqual(HEAPU8.slice(600, 664), fileBytes.slice(40, 104));
  }

  // Case 3: iovcnt=2 where BOTH iov[0] and iov[1] miss cache asynchronously.
  {
    const { stream, pending } = makeStream(() => false);
    const r = runFdRead(stream, pending, 64, [
      { ptr: 800, len: 25 },
      { ptr: 900, len: 75 },
    ]);
    assert.strictEqual(r.ret, 100);
    assert.strictEqual(r.unwinds, 2);
    assert.strictEqual(stream.position, 100);
    assert.deepStrictEqual(HEAPU8.slice(800, 825), fileBytes.slice(0, 25));
    assert.deepStrictEqual(HEAPU8.slice(900, 975), fileBytes.slice(25, 100));
  }

  // Case 4: iovcnt=2 partial EOF on iov[1] after async miss.
  {
    const { stream, pending } = makeStream(pos => pos < 490);
    stream.position = 480;
    const r = runFdRead(stream, pending, 64, [
      { ptr: 1024, len: 10 },
      { ptr: 1100, len: 64 },
    ]);
    assert.strictEqual(r.ret, 32);
    assert.strictEqual(r.unwinds, 1);
    assert.strictEqual(stream.position, 512);
    assert.deepStrictEqual(HEAPU8.slice(1024, 1034), fileBytes.slice(480, 490));
    assert.deepStrictEqual(HEAPU8.slice(1100, 1122), fileBytes.slice(490, 512));
  }

  // Case 5: positional read (offset defined) with iov[0] sync + iov[1] async.
  {
    const { stream, pending } = makeStream(pos => pos < 120);
    stream.position = 7;
    const r = runFdRead(stream, pending, 64, [
      { ptr: 1200, len: 20 },
      { ptr: 1300, len: 30 },
    ], 100);
    assert.strictEqual(r.ret, 50);
    assert.strictEqual(r.unwinds, 1);
    assert.strictEqual(stream.position, 7);
    assert.deepStrictEqual(HEAPU8.slice(1200, 1220), fileBytes.slice(100, 120));
    assert.deepStrictEqual(HEAPU8.slice(1300, 1330), fileBytes.slice(120, 150));
  }

  // Case 6: async error on iov[1] returns -1 and does not corrupt stream.position.
  {
    const { stream, pending } = makeStream(pos => pos < 20, 20);
    const r = runFdRead(stream, pending, 64, [
      { ptr: 1400, len: 20 },
      { ptr: 1500, len: 30 },
    ]);
    assert.strictEqual(r.ret, -1);
    assert.strictEqual(stream.position, 20);
  }

  // Case 7: MainLoop.resume() is suppressed during retromContentIOStartupPending.
  {
    MainLoop.resumed = 0;
    Module.retromContentIOStartupPending = true;
    const { stream, pending } = makeStream(() => false);
    const r1 = runFdRead(stream, pending, 64, [{ ptr: 1600, len: 16 }]);
    assert.strictEqual(r1.ret, 16);
    assert.strictEqual(MainLoop.resumed, 0);

    Module.retromContentIOStartupPending = false;
    const r2 = runFdRead(stream, pending, 64, [{ ptr: 1632, len: 16 }]);
    assert.strictEqual(r2.ret, 16);
    assert.strictEqual(MainLoop.resumed, 1);
  }

  // Case 8: retromWhenAsyncifyDone waits until rewind finishes.
  {
    const { stream, pending } = makeStream(() => false);
    writeIovecs(64, [{ ptr: 1700, len: 16 }]);
    let doneResolved = false;
    const invoke = () => {
      const r = doReadv(stream, 64, 1);
      if (Asyncify.state === Asyncify.State.Unwinding) {
        Asyncify.state = Asyncify.State.Normal;
        return undefined;
      }
      return r;
    };
    Module._onRewind = invoke;
    invoke();
    const waitPromise = Module.retromWhenAsyncifyDone().then(() => { doneResolved = true; });
    await Promise.resolve();
    assert.strictEqual(doneResolved, false);
    pending.shift()();
    await waitPromise;
    assert.strictEqual(doneResolved, true);
  }

  console.log("expose-content-io-asyncify runtime tests: PASS");
})().catch(err => {
  console.error(err);
  process.exit(1);
});
"""


def run_negative_case(tmp: Path, name: str, content: str, expected: str) -> None:
    target = tmp / f"{name}.js"
    target.write_text(content)
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), str(target)],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0 or expected not in proc.stderr:
        raise SystemExit(
            f"Negative case {name} failed: rc={proc.returncode} stderr={proc.stderr!r}"
        )


def verify_built_js(path: Path) -> None:
    payload = path.read_bytes()
    required = [
        b'Module["retromContentIOAsyncify"]=()=>Asyncify;',
        b'Module["retromWhenAsyncifyDone"]=()=>Asyncify.currData?Asyncify.whenDone():Promise.resolve();',
        b"StackSize:65536,",
        b'if(typeof MainLoop!="undefined"&&MainLoop.func&&!Module.retromContentIOStartupPending){MainLoop.resume()}',
        b"var retromReadvState=null;",
        b"if(Asyncify.state===Asyncify.State.Unwinding){",
    ]
    for marker in required:
        if marker not in payload:
            raise SystemExit(f"Built JS missing marker: {marker!r}")
    if b"importPattern=/^(fd_read|" not in payload and b"|fd_read|" not in payload:
        raise SystemExit("Built JS missing fd_read in Asyncify importPattern")
    print(f"Built JS Asyncify contract ({path.name}): PASS")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--built-js", type=Path)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as raw_tmp:
        tmp = Path(raw_tmp)
        target = tmp / "supermodel_libretro.js"
        target.write_text(FIXTURE_JS)
        subprocess.run([sys.executable, str(SCRIPT), str(target)], check=True)
        verify_built_js(target)

        # Idempotency rejection: patching twice must fail
        run_negative_case(tmp, "double", target.read_text(), "EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
        run_negative_case(
            tmp,
            "small-stack",
            FIXTURE_JS.replace("StackSize:65536,", "StackSize:8192,"),
            "EMULATORJS_RUNTIME_ASYNCIFY_STACK_SIZE_INVALID",
        )
        run_negative_case(
            tmp,
            "missing-fd-read",
            FIXTURE_JS.replace("fd_read|", ""),
            "EMULATORJS_RUNTIME_ASYNCIFY_FD_READ_MISSING",
        )

        node = shutil.which("node")
        if not node:
            raise SystemExit("node is required to execute doReadv Asyncify tests")
        driver = tmp / "driver.js"
        driver.write_text(NODE_DRIVER)
        subprocess.run([node, str(driver), str(target)], check=True)

    if args.built_js:
        verify_built_js(args.built_js)


if __name__ == "__main__":
    main()
