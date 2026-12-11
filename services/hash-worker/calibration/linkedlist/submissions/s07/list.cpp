// CS101 Assignment 6: a sorted linked list
// Implement the six functions marked TODO. printList and main are given.
#include <iostream>

struct Node {
    int value;
    Node* next;
};

Node* insertSorted(Node* head, int value)
{
    Node** slot = &head;
    while (*slot && (*slot)->value < value)
        slot = &(*slot)->next;
    *slot = new Node{value, *slot};
    return head;
}

Node* removeValue(Node* head, int value)
{
    for (Node** slot = &head; *slot; slot = &(*slot)->next)
    {
        if ((*slot)->value == value)
        {
            Node* victim = *slot;
            *slot = victim->next;
            delete victim;
            break;
        }
    }
    return head;
}

/* flip the links one node at a time */
Node* reverse(Node* head)
{
    Node* out = nullptr;
    while (head)
    {
        Node* nxt = head->next;
        head->next = out;
        out = head;
        head = nxt;
    }
    return out;
}

int length(const Node* head)
{
    int c = 0;
    for (; head; head = head->next)
        ++c;
    return c;
}

bool contains(const Node* head, int value)
{
    for (; head; head = head->next)
        if (head->value == value)
            return true;
    return false;
}

void freeList(Node* head)
{
    while (head)
    {
        Node* nxt = head->next;
        delete head;
        head = nxt;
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
