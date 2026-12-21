#!/usr/bin/env bash
# Fetch postfiatd at the pinned commit and verify HEAD + cited lines.
set -euo pipefail
PIN=0085a1ff885d6a446369cf73a4430f75af22be55
WORK="$(mktemp -d)"
echo "+ git init $WORK && cd $WORK"
git init -q "$WORK" && cd "$WORK"
echo "+ git remote add origin https://github.com/postfiatorg/postfiatd.git"
git remote add origin https://github.com/postfiatorg/postfiatd.git
echo "+ git fetch --depth 1 origin $PIN"
git fetch -q --depth 1 origin "$PIN"
echo "+ git checkout FETCH_HEAD"
git checkout -q FETCH_HEAD
echo "+ git rev-parse HEAD"
HEAD_SHA="$(git rev-parse HEAD)"
echo "$HEAD_SHA"
test "$HEAD_SHA" = "$PIN"
echo "PIN VERIFIED: HEAD == $PIN"
echo "+ grep -n baseLevel src/xrpld/app/misc/TxQ.h"
grep -n "baseLevel" src/xrpld/app/misc/TxQ.h
echo "+ grep -n retrySequencePercent src/xrpld/app/misc/TxQ.h"
grep -n "retrySequencePercent" src/xrpld/app/misc/TxQ.h
echo "+ grep -n telCAN_NOT_QUEUE_FEE include/xrpl/protocol/TER.h"
grep -n "telCAN_NOT_QUEUE_FEE" include/xrpl/protocol/TER.h
echo "+ grep -n terQUEUED src/xrpld/app/misc/detail/TxQ.cpp"
grep -n "terQUEUED" src/xrpld/app/misc/detail/TxQ.cpp
echo "+ grep -n scaleFeeLevel src/xrpld/app/misc/detail/TxQ.cpp"
grep -n "scaleFeeLevel" src/xrpld/app/misc/detail/TxQ.cpp
echo "+ grep -n lftNormalFee src/xrpld/app/misc/LoadFeeTrack.h"
grep -n "lftNormalFee" src/xrpld/app/misc/LoadFeeTrack.h
echo "+ grep -n raiseLocalFee src/xrpld/app/misc/detail/LoadFeeTrack.cpp"
grep -n "raiseLocalFee" src/xrpld/app/misc/detail/LoadFeeTrack.cpp
echo "UPSTREAM PIN CHECK PASS"
