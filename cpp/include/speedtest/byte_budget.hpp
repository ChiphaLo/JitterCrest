#pragma once

#include <algorithm>
#include <cstdint>
#include <deque>
#include <utility>

namespace speedtest::detail {
struct ByteBudget {
    using Bucket = std::pair<std::uint64_t, std::uint64_t>;
    std::deque<Bucket> entries;
    std::uint64_t total{};

    void prune(std::uint64_t cutoff) {
        while (!entries.empty() && entries.front().first <= cutoff) {
            total -= entries.front().second;
            entries.pop_front();
        }
    }

    std::uint64_t add(std::uint64_t now, std::uint64_t bytes) {
        const auto bucket = now / 1000 * 1000;
        if (entries.empty() || bucket > entries.back().first)
            entries.emplace_back(bucket, bytes);
        else if (bucket == entries.back().first)
            entries.back().second += bytes;
        else {
            // Wall time can move backwards. Keep the buckets ordered even in that case.
            const auto entry = locate(bucket);
            if (entry == entries.end() || entry->first != bucket)
                entries.emplace(entry, bucket, bytes);
            else
                entry->second += bytes;
        }
        total += bytes;
        return bucket;
    }

    bool refund(std::uint64_t bucket, std::uint64_t bytes) {
        const auto entry = locate(bucket);
        if (entry == entries.end() || entry->first != bucket)
            return false;
        const auto amount = std::min(bytes, entry->second);
        total -= amount;
        entry->second -= amount;
        if (entry->second == 0)
            entries.erase(entry);
        return true;
    }

  private:
    auto locate(std::uint64_t bucket) -> std::deque<Bucket>::iterator {
        return std::lower_bound(entries.begin(), entries.end(), bucket,
                                [](const auto &entry, auto at) { return entry.first < at; });
    }
};
} // namespace speedtest::detail
