#include <cstdio>
#include "account.h"

Account::Account(const std::string& owner, double openingBalance) {
    owner_ = owner;
    balance_ = openingBalance < 0 ? 0 : openingBalance;
}

const std::string& Account::owner() const { return owner_; }
double Account::balance() const { return balance_; }

void Account::record(const char* kind, double amount) {
    Transaction t;
    t.kind = kind;
    t.amount = amount;
    t.balanceAfter = balance_;
    history_.push_back(t);
}

bool Account::deposit(double amount) {
    if (!(amount > 0)) return false;
    balance_ = balance_ + amount;
    record("deposit", amount);
    return true;
}

bool Account::withdraw(double amount) {
    if (amount > 0 && amount <= balance_) {
        balance_ = balance_ - amount;
        record("withdraw", amount);
        return true;
    }
    return false;
}

// reuse withdraw/deposit so the checks live in one place
bool Account::transferTo(Account& other, double amount) {
    if (!withdraw(amount)) return false;
    history_.back().kind = "transfer-out";
    other.deposit(amount);
    other.history_.back().kind = "transfer-in";
    return true;
}

void Account::applyInterest(double rate) {
    double earned = balance_ * rate;
    if (earned > 0) {
        balance_ += earned;
        record("interest", earned);
    }
}

const std::vector<Transaction>& Account::history() const { return history_; }

void Account::printStatement() const {
    printf("=== %s ===\n", owner_.c_str());
    for (size_t i = 0; i < history_.size(); ++i) {
        const Transaction& t = history_[i];
        printf("%2zu. %-13s %9.2f -> %9.2f\n", i + 1, t.kind.c_str(), t.amount, t.balanceAfter);
    }
    printf("Current balance: %.2f\n\n", balance_);
}
