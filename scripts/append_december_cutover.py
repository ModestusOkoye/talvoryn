"""One-time extension of the pinned recovery input with two independently verified UTC days."""
import hashlib,io,json,sys,zipfile
from pathlib import Path
p=Path(sys.argv[1])
raw=p.read_bytes()
assert hashlib.sha256(raw).hexdigest()=="5609fa48731dcd11f922d66430f83807159db545f8cda865ad01f04b0510ba68"
with zipfile.ZipFile(io.BytesIO(raw)) as z:
    d=json.loads(z.read("supply-daily.json"))
    v=json.loads(z.read("supply-validation.json"))
assert v["allBlockchainChecksPassed"] is True and v["dailySupplyConservation"]=="passed"
assert d["dailyMonthlyReconciliation"]=="passed"
assert [r["date"] for r in d["daily"]]==["2026-12-01","2026-12-02"]
out=Path(sys.argv[2])/"supply-daily.json"
b=json.loads(out.read_text())
assert len(b["daily"])==5 and b["daily"][-1]["date"]=="2026-11-30"
b["daily"]+=d["daily"]
for left,right in zip(b["daily"],b["daily"][1:]):
    assert left["endBlock"]==right["startBlock"]
for k,x in d["boundaries"].items():
    assert k not in b["boundaries"] or b["boundaries"][k]==x
    b["boundaries"][k]=x
out.write_text(json.dumps(b))
print("All seven verified dates form one continuous chain.")
