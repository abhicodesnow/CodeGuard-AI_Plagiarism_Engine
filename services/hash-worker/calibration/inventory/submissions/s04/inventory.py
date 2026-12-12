import sys
from functools import cmp_to_key


def parse_line(line):
    try:
        name, qty, cost = line.split()
        qty = int(qty)
        cost = float(cost)
    except ValueError:
        return None
    return (name, qty, cost)


def stock_values(items):
    values = {}
    for name, qty, cost in items:
        values[name] = values.get(name, 0) + qty * cost
    return values


def total_value(items):
    return sum(stock_values(items).values())


def most_valuable(items):
    values = stock_values(items)
    best = None
    for name in values:
        if best is None or values[name] > values[best]:
            best = name
    return best


def low_stock(items, limit=5):
    names = []
    for item in items:
        if item[1] >= limit:
            continue
        names.append(item[0])
    return names


def compare(a, b):
    va, vb = a[1] * a[2], b[1] * b[2]
    if va != vb:
        return -1 if va > vb else 1
    if a[0] != b[0]:
        return -1 if a[0] < b[0] else 1
    return 0


def by_value(items):
    return sorted(items, key=cmp_to_key(compare))


def main():
    items = []
    for line in sys.stdin:
        item = parse_line(line)
        if item is None:
            print(f"skipping: {line.strip()}", file=sys.stderr)
            continue
        items.append(item)
    if not items:
        print("no items")
        return
    print(f"total value: {total_value(items):.2f}")
    print(f"most valuable: {most_valuable(items)}")
    print("low stock:", ", ".join(low_stock(items)) or "none")
    for name, quantity, price in by_value(items):
        print(f"{name:<12}{quantity:>6}{quantity * price:>12.2f}")


if __name__ == "__main__":
    main()
