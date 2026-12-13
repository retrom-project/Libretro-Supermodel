#!/usr/bin/env python3
"""Expose the pinned EmulatorJS Asyncify runtime to its shared virtual FS mount."""

import sys
from pathlib import Path


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    path = Path(sys.argv[1])
    payload = path.read_bytes()
    marker = b"var Asyncify={"
    if payload.count(marker) != 1 or b"retromContentIOAsyncify" in payload:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    if b"StackSize:65536," not in payload:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_STACK_SIZE_INVALID")
    if b"importPattern=/^(fd_read|" not in payload and b"|fd_read|" not in payload:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_FD_READ_MISSING")
    payload = payload.replace(
        marker,
        b'Module["retromContentIOAsyncify"]=()=>Asyncify;'
        b'Module["retromWhenAsyncifyDone"]=()=>Asyncify.currData?Asyncify.whenDone():Promise.resolve();'
        b"var Asyncify={",
        1,
    )
    # callMain can suspend before the game loop is ready; EmulatorJS resumes it
    # after Asyncify finishes the startup rewind.
    resume = b'if(typeof MainLoop!="undefined"&&MainLoop.func){MainLoop.resume()}'
    if payload.count(resume) != 1:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    payload = payload.replace(
        resume,
        b'if(typeof MainLoop!="undefined"&&MainLoop.func&&!Module.retromContentIOStartupPending){MainLoop.resume()}',
        1,
    )
    # A single WASI fd_read may include several iovecs (musl __stdio_read uses
    # iovcnt == 2). Two issues arise when FS.read suspends via Asyncify:
    # 1. Asyncify.handleSleep returns the stale handleSleepReturnValue from the
    #    previous sleep while unwinding, causing FS.read to corrupt
    #    stream.position before returning.
    # 2. If iov[0] succeeded synchronously and iov[1] suspends, rewinding re-enters
    #    doReadv from the start; without saving (i, ret), iov[0] would consume
    #    iov[1]'s wake value and corrupt both ret and stream.position.
    do_readv = (
        b"var doReadv=(stream,iov,iovcnt,offset)=>{"
        b"var ret=0;for(var i=0;i<iovcnt;i++){"
        b"var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;"
        b"var curr=FS.read(stream,HEAP8,ptr,len,offset);"
        b"if(curr<0)return-1;"
        b"ret+=curr;if(curr<len)break;"
        b'if(typeof offset!="undefined"){offset+=curr}'
        b"}return ret};"
    )
    if payload.count(do_readv) != 1:
        raise SystemExit("EMULATORJS_RUNTIME_ASYNCIFY_INVALID")
    patched_do_readv = (
        b"var retromReadvState=null;"
        b"var doReadv=(stream,iov,iovcnt,offset)=>{"
        b"var ret=0,i=0;"
        b"if(Asyncify.state===Asyncify.State.Rewinding&&retromReadvState){"
        b"i=retromReadvState.i;ret=retromReadvState.ret;iov+=i*8;"
        b'if(typeof offset!="undefined")offset+=ret;'
        b"retromReadvState=null"
        b"}else{retromReadvState=null}"
        b"for(;i<iovcnt;i++){"
        b"var ptr=HEAPU32[iov>>2];var len=HEAPU32[iov+4>>2];iov+=8;"
        b"var pos=stream.position;"
        b"var curr=FS.read(stream,HEAP8,ptr,len,offset);"
        b"if(Asyncify.state===Asyncify.State.Unwinding){"
        b'if(typeof offset=="undefined")stream.position=pos;'
        b"retromReadvState={i,ret};return 0"
        b"}"
        b'if(curr<0){if(typeof offset=="undefined")stream.position=pos;return-1}'
        b"ret+=curr;if(curr<len)break;"
        b'if(typeof offset!="undefined"){offset+=curr}'
        b"}return ret};"
    )
    payload = payload.replace(do_readv, patched_do_readv, 1)
    path.write_bytes(payload)


if __name__ == "__main__":
    main()
