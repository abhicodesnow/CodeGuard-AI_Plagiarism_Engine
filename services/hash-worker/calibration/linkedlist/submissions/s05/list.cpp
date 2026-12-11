// CS101 Assignment 6: a sorted linked list
// Implement the six functions marked TODO. printList and main are given.
#include <iostream>

struct Node {
    int value;
    Node* next;
};

Node* insertSorted(Node* head, int value) {
    Node* item = new Node{value, nullptr};
    if (!head || head->value >= value) {
        item->next = head;
        return item;
    }
    Node* at;
    for (at = head; at->next && at->next->value < value; at = at->next) {
    }
    item->next = at->next;
    at->next = item;
    return head;
}

Node* removeValue(Node* head, int value) {
    if (!head) return head;
    if (head->value == value) {
        Node* newHead = head->next;
        delete head;
        return newHead;
    }
    for (Node* at = head; at->next; at = at->next) {
        if (at->next->value == value) {
            Node* old = at->next;
            at->next = old->next;
            delete old;
            break;
        }
    }
    return head;
}

Node* reverse(Node* head) {
    Node* before = nullptr;
    for (Node *at = head, *after; at; at = after) {
        after = at->next;
        at->next = before;
        before = at;
    }
    return before;
}

int length(const Node* head) {
    int len = 0;
    for (const Node* at = head; at; at = at->next) len++;
    return len;
}

bool contains(const Node* head, int value) {
    for (const Node* at = head; at; at = at->next)
        if (at->value == value) return true;
    return false;
}

void freeList(Node* head) {
    for (Node *at = head, *after; at; at = after) {
        after = at->next;
        delete at;
    }
}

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
