// CS101 Assignment 4: bank accounts
// Implement every member function of Account in account.cpp.
#ifndef ACCOUNT_H
#define ACCOUNT_H

#include <string>
#include <vector>

struct Transaction {
    std::string kind;      // "open", "deposit", "withdraw", "transfer-in", "transfer-out", "interest"
    double amount;
    double balanceAfter;
};

class Account {
public:
    Account(const std::string& owner, double openingBalance);

    const std::string& owner() const;
    double balance() const;

    // Returns false (and changes nothing) if amount <= 0.
    bool deposit(double amount);
    // Returns false (and changes nothing) if amount <= 0 or more than the balance.
    bool withdraw(double amount);
    // Moves amount to other; false if the withdrawal would fail.
    bool transferTo(Account& other, double amount);
    // Adds rate * balance as interest (rate 0.01 = 1%).
    void applyInterest(double rate);

    const std::vector<Transaction>& history() const;
    void printStatement() const;

private:
    std::string owner_;
    double balance_;
    std::vector<Transaction> history_;

    void record(const char* kind, double amount);
};

#endif
