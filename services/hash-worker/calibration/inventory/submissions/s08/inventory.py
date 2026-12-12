# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


DEBUG = False


def debug(*args):
    if DEBUG:
        print("[debug]", *args, file=sys.stderr)


def parse_line(line):
    words = line.split()
    debug("parsing", words)
    if len(words) == 3 and words[1].isdigit():
        try:
            return (words[0], int(words[1]), float(words[2]))
        except ValueError:
            pass
    return None


def total_value(items):
    s = 0
    for i in range(len(items)):
        s = s + items[i][1] * items[i][2]
    debug("total", s)
    return s


def most_valuable(items):
    if not items:
        return None
    best = 0
    for i in range(1, len(items)):
        if items[i][1] * items[i][2] > items[best][1] * items[best][2]:
            best = i
    return items[best][0]


def low_stock(items, limit=5):
    low = []
    for i in range(len(items)):
        if items[i][1] < limit:
            low.append(items[i][0])
    return low


def unused_average(items):
    if not items:
        return 0
    return total_value(items) / len(items)


def by_value(items):
    result = list(items)
    n = len(result)
    for i in range(n):
        top = i
        for j in range(i + 1, n):
            vj = result[j][1] * result[j][2]
            vt = result[top][1] * result[top][2]
            if vj > vt or (vj == vt and result[j][0] < result[top][0]):
                top = j
        result[i], result[top] = result[top], result[i]
    return result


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
