# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


def by_value(stock):
    result = sorted(stock, key=lambda entry: entry[0])
    result.sort(key=worth, reverse=True)
    return result


def low_stock(stock, limit=5):
    return [entry[0] for entry in stock if entry[1] < limit]


def worth(entry):
    return entry[1] * entry[2]


def most_valuable(stock):
    if not stock:
        return None
    return max(stock, key=worth)[0]


def total_value(stock):
    return sum(worth(entry) for entry in stock)


def parse_line(line):
    columns = [c for c in line.strip().split(" ") if c]
    if len(columns) < 3:
        return None
    try:
        amount = int(columns[1])
        cost = float(columns[2])
    except ValueError:
        return None
    if amount < 0 or cost < 0:
        return None
    return (columns[0], amount, cost)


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
