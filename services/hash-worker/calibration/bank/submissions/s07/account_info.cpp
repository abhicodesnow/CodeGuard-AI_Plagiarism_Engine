#include "account.h"
#include <iomanip>
#include <iostream>

Account::Account(const std::string& owner, double openingBalance)
    : owner_(owner), balance_(openingBalance) {
    history_.push_back({"open", openingBalance, openingBalance});
}

const std::string& Account::owner() const { return owner_; }

double Account::balance() const { return balance_; }

const std::vector<Transaction>& Account::history() const { return history_; }

void Account::printStatement() const {
    std::cout << "Statement for " << owner_ << "\n";
    std::cout << std::fixed << std::setprecision(2);
    for (size_t n = 0; n < history_.size(); n++) {
        std::cout << "  " << std::left << std::setw(14) << history_[n].kind
                  << std::right << std::setw(10) << history_[n].amount
                  << std::setw(12) << history_[n].balanceAfter << "\n";
    }
    std::cout << "  balance: " << balance_ << "\n";
}
