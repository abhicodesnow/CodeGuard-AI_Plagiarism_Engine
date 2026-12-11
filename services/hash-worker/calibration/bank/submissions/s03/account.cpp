#include <iostream>
#include <iomanip>
#include "account.h"

static bool valid(double amount) {
    return amount > 0;
}

Account::Account(const std::string& owner, double openingBalance)
    : owner_(owner), balance_(0) {
    if (valid(openingBalance)) {
        balance_ = openingBalance;
        history_.push_back(Transaction{"open", openingBalance, balance_});
    }
}

const std::string& Account::owner() const {
    return owner_;
}

double Account::balance() const {
    return balance_;
}

bool Account::deposit(double amount) {
    if (!valid(amount)) return false;
    balance_ += amount;
    history_.push_back(Transaction{"deposit", amount, balance_});
    return true;
}

bool Account::withdraw(double amount) {
    if (!valid(amount)) return false;
    if (amount > balance_) return false;
    balance_ -= amount;
    history_.push_back(Transaction{"withdraw", amount, balance_});
    return true;
}

bool Account::transferTo(Account& other, double amount) {
    if (!valid(amount)) return false;
    if (amount > balance_) return false;
    if (&other == this) return false;
    balance_ -= amount;
    other.balance_ += amount;
    history_.push_back(Transaction{"transfer-out", amount, balance_});
    other.history_.push_back(Transaction{"transfer-in", amount, other.balance_});
    return true;
}

void Account::applyInterest(double rate) {
    if (!valid(rate)) return;
    double gain = balance_ * rate;
    balance_ += gain;
    history_.push_back(Transaction{"interest", gain, balance_});
}

const std::vector<Transaction>& Account::history() const {
    return history_;
}

void Account::printStatement() const {
    std::cout << owner_ << "'s statement\n" << std::fixed << std::setprecision(2);
    for (std::size_t i = 0; i < history_.size(); i++) {
        std::cout << std::setw(3) << i << "  " << std::setw(13) << std::left << history_[i].kind
                  << std::right << std::setw(9) << history_[i].amount << "  balance "
                  << history_[i].balanceAfter << "\n";
    }
}
