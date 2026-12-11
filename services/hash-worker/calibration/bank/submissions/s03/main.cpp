#include <iostream>
#include "account.h"

int main() {
    Account alice("Alice", 100.0);
    Account bob("Bob", 50.0);

    alice.deposit(25.5);
    if (!alice.withdraw(500)) {
        std::cout << "withdrawal refused\n";
    }
    if (!alice.transferTo(bob, 40)) {
        std::cout << "transfer refused\n";
    }
    bob.applyInterest(0.02);
    bob.withdraw(10);

    alice.printStatement();
    bob.printStatement();
    std::cout << "history entries: " << alice.history().size() + bob.history().size() << "\n";
    return 0;
}
