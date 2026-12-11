// CS101 Assignment 6: a sorted linked list
// Implement the six functions marked TODO. printList and main are given.
#include <iostream>

struct Node {
    int value;
    Node* next;
};

// Walks a pointer to the link to change instead of keeping a "previous" node.
Node* insertSorted(Node* head, int value) {
    Node** link = &head;
    while (*link && (*link)->value < value) {
        link = &(*link)->next;
    }
    *link = new Node{value, *link};
    return head;
}

Node* removeValue(Node* head, int value) {
    for (Node** link = &head; *link; link = &(*link)->next) {
        if ((*link)->value == value) {
            Node* doomed = *link;
            *link = doomed->next;
            delete doomed;
            break;
        }
    }
    return head;
}

Node* reverse(Node* head) {
    Node* reversed = nullptr;
    while (head) {
        Node* rest = head->next;
        head->next = reversed;
        reversed = head;
        head = rest;
    }
    return reversed;
}

int length(const Node* head) {
    int count = 0;
    for (; head; head = head->next) ++count;
    return count;
}

bool contains(const Node* head, int value) {
    for (; head; head = head->next) {
        if (head->value == value) {
            return true;
        }
    }
    return false;
}

void freeList(Node* head) {
    while (head) {
        Node* rest = head->next;
        delete head;
        head = rest;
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
