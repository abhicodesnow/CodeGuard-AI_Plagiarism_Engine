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
    if (head == nullptr || value <= head->value) {
        Node* n = new Node;
        n->value = value;
        n->next = head;
        return n;
    }
    head->next = insertSorted(head->next, value);
    return head;
}

Node* removeValue(Node* head, int value) {
    if (head == nullptr) return nullptr;
    if (head->value == value) {
        Node* rest = head->next;
        delete head;
        return rest;
    }
    head->next = removeValue(head->next, value);
    return head;
}

Node* reverse(Node* head) {
    Node* result = nullptr;
    Node* walker = head;
    while (walker) {
        Node* following = walker->next;
        walker->next = result;
        result = walker;
        walker = following;
    }
    return result;
}

int length(const Node* head) {
    return head == nullptr ? 0 : 1 + length(head->next);
}

bool contains(const Node* head, int value) {
    if (head == nullptr) return false;
    return head->value == value || contains(head->next, value);
}

void freeList(Node* head) {
    if (head == nullptr) return;
    freeList(head->next);
    delete head;
}
