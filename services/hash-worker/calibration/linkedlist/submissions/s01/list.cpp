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

Node* insertSorted(Node* head, int value) {
    Node* node = new Node{value, nullptr};
    if (head == nullptr || value < head->value) {
        node->next = head;
        return node;
    }
    Node* cur = head;
    while (cur->next != nullptr && cur->next->value <= value) {
        cur = cur->next;
    }
    node->next = cur->next;
    cur->next = node;
    return head;
}

Node* removeValue(Node* head, int value) {
    Node* prev = nullptr;
    Node* cur = head;
    while (cur != nullptr && cur->value != value) {
        prev = cur;
        cur = cur->next;
    }
    if (cur == nullptr) return head;
    if (prev == nullptr) head = cur->next;
    else prev->next = cur->next;
    delete cur;
    return head;
}

Node* reverse(Node* head) {
    Node* prev = nullptr;
    while (head != nullptr) {
        Node* next = head->next;
        head->next = prev;
        prev = head;
        head = next;
    }
    return prev;
}

int length(const Node* head) {
    int n = 0;
    while (head != nullptr) {
        n++;
        head = head->next;
    }
    return n;
}

bool contains(const Node* head, int value) {
    while (head != nullptr) {
        if (head->value == value) return true;
        head = head->next;
    }
    return false;
}

void freeList(Node* head) {
    while (head != nullptr) {
        Node* next = head->next;
        delete head;
        head = next;
    }
}
