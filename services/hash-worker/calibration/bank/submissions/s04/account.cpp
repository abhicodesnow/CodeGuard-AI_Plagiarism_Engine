#include "account.h"

#include <iostream>
#include <sstream>
#include <iomanip>

namespace {
std::string money(double value) {
    std::ostringstream out;
    out << std::fixed << std::setprecision(2) << value;
    return out.str();
}
}  // namespace

Account::Account(const std::string& owner, double openingBalance)
    : owner_(owner), balance_(openingBalance), history_() {}

const std::string& Account::owner() const { return owner_; }
double Account::balance() const { return balance_; }

bool Account::deposit(double amount) {
    bool ok = amount > 0;
    if (ok) {
        balance_ += amount;
        Transaction t = {"deposit", amount, balance_};
        history_.push_back(t);
    }
    return ok;
}

bool Account::withdraw(double amount) {
    bool ok = amount > 0 && balance_ >= amount;
    if (ok) {
        balance_ -= amount;
        Transaction t = {"withdraw", amount, balance_};
        history_.push_back(t);
    }
    return ok;
}

bool Account::transferTo(Account& other, double amount) {
    if (this == &other) return false;
    bool ok = amount > 0 && balance_ >= amount;
    if (ok) {
        balance_ -= amount;
        history_.push_back({"transfer-out", amount, balance_});
        other.deposit(amount);
        other.history_.back().kind = "transfer-in";
    }
    return ok;
}

void Account::applyInterest(double rate) {
    double extra = balance_ * rate;
    if (extra <= 0) return;
    balance_ += extra;
    history_.push_back({"interest", extra, balance_});
}

const std::vector<Transaction>& Account::history() const { return history_; }

void Account::printStatement() const {
    std::string text = "Account of " + owner_ + "\n";
    int line = 1;
    for (const auto& t : history_) {
        text += std::to_string(line++) + ") " + t.kind + ": " + money(t.amount) + " (balance " +
                money(t.balanceAfter) + ")\n";
    }
    text += "Balance now: " + money(balance_) + "\n";
    std::cout << text;
}
