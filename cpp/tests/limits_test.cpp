#include "speedtest/limits.hpp"
#include "speedtest/detail/byte_budget.hpp"
#include <iostream>
#include <thread>
namespace {
void require(bool value) {
    if (!value)
        throw std::runtime_error("limits invariant failed");
}
} // namespace
int main() {
    using namespace speedtest;
    require(limit_key("203.0.113.7") == "203.0.113.7");
    require(limit_key("::ffff:203.0.113.7") == "203.0.113.7");
    require(limit_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == "2001:db8:1:2::/64");
    require(limit_key("2001:db8:1:2::1") == limit_key("2001:db8:1:2:ffff::9"));
    require(limit_key("2001:db8:1:3::1") != limit_key("2001:db8:1:2::1"));
    auto cfg = Config::from_environment(
        [](std::string_view) -> std::optional<std::string> { return std::nullopt; });
    cfg.max_active_global = 2;
    cfg.max_active_per_ip = 1;
    cfg.download_budget = 100;
    cfg.upload_budget = 80;
    Limits limits(cfg);
    {
        auto first = limits.active("one");
        require(std::holds_alternative<ActiveLease>(first));
        require(std::get<ActiveError>(limits.active("one")) == ActiveError::per_ip);
        auto second = limits.active("two");
        require(limits.active_count() == 2);
        require(std::get<ActiveError>(limits.active("three")) == ActiveError::global);
    }
    require(limits.active_count() == 0);
    {
        auto r = limits.reserve_download("one", 100);
        require(r.has_value());
        require(!limits.consume("one", 1, Direction::download));
        r->produced(40);
    }
    require(limits.consume("one", 60, Direction::download));
    require(!limits.consume("one", 1, Direction::download));
    require(limits.consume("one", 80, Direction::upload));
    require(!limits.consume("one", 1, Direction::upload));
    // Out-of-order wall-clock buckets must still expire, merge and refund by bucket.
    detail::ByteBudget credits;
    require(credits.add(5001, 25) == 5000);
    require(credits.add(7500, 100) == 7000);
    require(credits.add(6200, 12) == 6000);
    require(credits.add(6800, 8) == 6000);
    require(credits.add(7999, 1) == 7000);
    require(credits.total == 146);
    credits.prune(5999);
    require(credits.total == 121 && credits.entries.size() == 2);
    require(!credits.refund(5000, 25));
    require(credits.refund(7000, 17) && credits.total == 104);
    credits.prune(6000);
    require(credits.total == 84);
    require(credits.refund(7000, 100) && credits.entries.empty() && credits.total == 0);
    {
        auto r = limits.reserve_download("completed", 100);
        require(r.has_value());
        r->produced(100);
    }
    require(!limits.consume("completed", 1, Direction::download));
    RateTable rate;
    const auto now = Clock::now();
    const RateOptions standard{.maximum = 1, .map_maximum = 2};
    require(rate.check("a", standard, now));
    require(!rate.check("a", standard, now + std::chrono::seconds(10)));
    require(rate.check("a", standard, now + std::chrono::milliseconds(10001)));
    require(rate.check("b", standard, now));
    require(rate.check("c", standard, now));
    require(rate.size() == 2);
    RateTable cancel;
    const RateOptions c{.maximum = 1, .map_maximum = 2, .kind = RateKind::cancel};
    require(cancel.check("a", c, now));
    require(cancel.check("a", c, now + std::chrono::seconds(10)));
    cfg.max_active_global = 128;
    cfg.max_active_per_ip = 16;
    Limits concurrent(cfg);
    std::vector<std::jthread> threads;
    for (int i = 0; i < 4; ++i)
        threads.emplace_back([&concurrent] {
            for (int n = 0; n < 1000; ++n) {
                auto lease = concurrent.active("shared");
                require(std::holds_alternative<ActiveLease>(lease));
                (void)concurrent.rate("shared", true);
            }
        });
    threads.clear();
    require(concurrent.active_count() == 0);
    std::cout << "RAII limits and concurrent accounting passed\n";
}
