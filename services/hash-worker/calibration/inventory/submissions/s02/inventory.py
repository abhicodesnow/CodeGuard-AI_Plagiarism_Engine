# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


def parse_line(line):
    fields = line.strip().split(" ")
    fields = [f for f in fields if f]
    if len(fields) < 3:
        return None
    try:
        quantity = int(fields[1])
        price = float(fields[2])
    except ValueError:
        return None
    if quantity < 0 or price < 0:
        return None
    return (fields[0], quantity, price)


def value_of(item):
    return item[1] * item[2]


def total_value(items):
    return sum(value_of(item) for item in items)


def most_valuable(items):
    if len(items) == 0:
        return None
    return max(items, key=value_of)[0]


def low_stock(items, limit=5):
    return [item[0] for item in items if item[1] < limit]


def by_value(items):
    ordered = sorted(items, key=lambda item: item[0])
    ordered.sort(key=value_of, reverse=True)
    return ordered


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
