d = {}
s = ""
for _ in range(20000):
    s += "x"
d["data"] = s
total = 0
for _ in range(20000):
    total += len(d["data"])
print(total)
