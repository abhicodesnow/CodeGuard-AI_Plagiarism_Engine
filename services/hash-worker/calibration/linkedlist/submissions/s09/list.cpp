// CS101 Assignment 6: a sorted linked list
// Implement the six functions marked TODO. printList and main are given.
#include <iostream>

struct Node {
    int value;
    Node* next;
};

// TODO: insert value so the list stays sorted (ascending); return the new head
Node* insertSorted(Node* head, int value);
// TODO: remove the first node holding value, if any; return the new head
Node* removeValue(Node* head, int value);
// TODO: reverse the list in place; return the new head
Node* reverse(Node* head);
// TODO: number of nodes
int length(const Node* head);
// TODO: true if value is in the list
bool contains(const Node* head, int value);
// TODO: delete every node
void freeList(Node* head);

void printList(const Node* head) {
    std::cout << "[";
    for (const Node* n = head; n != nullptr; n = n->next) {
        std::cout << n->value;
        if (n->next != nullptr) std::cout << ", ";
    }
    std::cout << "]\n";
}

int main() {
    Node* list = nullptr;
    int values[] = {5, 1, 9, 3, 7, 3};
    for (int v : values) {
        list = insertSorted(list, v);
    }
    printList(list);
    std::cout << "length: " << length(list) << "\n";
    std::cout << "contains 7: " << (contains(list, 7) ? "yes" : "no") << "\n";
    list = removeValue(list, 3);
    list = removeValue(list, 42);
    printList(list);
    list = reverse(list);
    printList(list);
    freeList(list);
    return 0;
}

// ---- my code ----

static bool verbose = false;

Node* makeNode(int value, Node* next) {
    Node* n = new Node;
    n->value = value;
    n->next = next;
    if (verbose) {
        std::cerr << "new node " << value << "\n";
    }
    return n;
}

int sum(const Node* head) {
    int total = 0;
    for (const Node* walk = head; walk != nullptr; walk = walk->next) {
        total += walk->value;
    }
    return total;
}

int maxValue(const Node* head) {
    int best = head ? head->value : 0;
    for (const Node* walk = head; walk != nullptr; walk = walk->next) {
        if (walk->value > best) best = walk->value;
    }
    return best;
}

void printBackwards(const Node* head) {
    if (head == nullptr) return;
    printBackwards(head->next);
    std::cout << head->value << " ";
}

Node* insertSorted(Node* head, int value) {
    if (head == nullptr) {
        return makeNode(value, nullptr);
    }
    if (value < head->value) {
        return makeNode(value, head);
    }
    Node* walk = head;
    int steps = 0;
    while (walk->next != nullptr) {
        if (walk->next->value > value) {
            break;
        }
        walk = walk->next;
        steps++;
    }
    if (verbose) {
        std::cerr << "inserted after " << steps << " steps\n";
    }
    walk->next = makeNode(value, walk->next);
    return head;
}

Node* removeValue(Node* head, int value) {
    if (head == nullptr) {
        return nullptr;
    }
    if (head->value == value) {
        Node* second = head->next;
        delete head;
        return second;
    }
    Node* walk = head;
    while (walk->next != nullptr && walk->next->value != value) {
        walk = walk->next;
    }
    if (walk->next != nullptr) {
        Node* target = walk->next;
        walk->next = target->next;
        delete target;
    } else if (verbose) {
        std::cerr << value << " not found\n";
    }
    return head;
}

Node* reverse(Node* head) {
    if (head == nullptr || head->next == nullptr) {
        return head;
    }
    Node* rest = reverse(head->next);
    head->next->next = head;
    head->next = nullptr;
    return rest;
}

int length(const Node* head) {
    int size = 0;
    for (const Node* walk = head; walk != nullptr; walk = walk->next) {
        size++;
    }
    if (verbose) {
        std::cerr << "sum " << sum(head) << ", max " << maxValue(head) << "\n";
        printBackwards(head);
    }
    return size;
}

bool contains(const Node* head, int value) {
    for (const Node* walk = head; walk != nullptr; walk = walk->next) {
        if (walk->value == value) {
            return true;
        }
    }
    return false;
}

void freeList(Node* head) {
    int freed = 0;
    while (head != nullptr) {
        Node* second = head->next;
        delete head;
        head = second;
        freed++;
    }
    if (verbose) {
        std::cerr << "freed " << freed << " nodes\n";
    }
}
