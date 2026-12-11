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

int length(const Node* head) {
    int total = 0;
    for (const Node* p = head; p; p = p->next) {
        ++total;
    }
    return total;
}

bool contains(const Node* head, int value) {
    const Node* p;
    for (p = head; p && p->value != value; p = p->next) {
    }
    return p;
}

void freeList(Node* head) {
    for (Node* p = head; p;) {
        Node* victim = p;
        p = p->next;
        delete victim;
    }
}

Node* reverse(Node* head) {
    Node dummy{0, nullptr};
    for (; head;) {
        Node* moving = head;
        head = head->next;
        moving->next = dummy.next;
        dummy.next = moving;
    }
    return dummy.next;
}

Node* removeValue(Node* head, int value) {
    Node dummy{0, head};
    for (Node* p = &dummy; p->next; p = p->next) {
        if (value == p->next->value) {
            Node* gone = p->next;
            p->next = gone->next;
            delete gone;
            break;
        }
    }
    return dummy.next;
}

Node* insertSorted(Node* head, int value) {
    Node dummy{0, head};
    Node* p = &dummy;
    for (; p->next && value > p->next->value; p = p->next) {
    }
    Node* fresh = new Node;
    fresh->value = value;
    fresh->next = p->next;
    p->next = fresh;
    return dummy.next;
}
