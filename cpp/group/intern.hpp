#pragma once

#include <algorithm>
#include <cstdint>
#include <deque>
#include <functional>
#include <limits>
#include <stdexcept>
#include <utility>
#include <vector>

namespace gjp::detail {

using Index = std::uint32_t;
constexpr Index empty_slot = std::numeric_limits<Index>::max();

// Values are stored once. Hash collisions are resolved with full equality,
// never by treating a fingerprint or a bitmap position as an identity.
template<class Value, class Hash>
class InternPool {
public:
    template<class V>
    Index intern(V&& value) {
        if ((values_.size() + 1) * 10 > slots_.size() * 7)
            grow();
        const auto where = slot(value, slots_);
        if (slots_[where] != empty_slot)
            return slots_[where];
        if (values_.size() >= empty_slot)
            throw std::length_error("Interned identifier space exhausted");
        const auto id = static_cast<Index>(values_.size());
        values_.push_back(std::forward<V>(value));
        slots_[where] = id;
        return id;
    }

    // deque keeps these references valid while other values are interned.
    const Value& operator[](Index id) const { return values_.at(id); }
    std::size_t size() const { return values_.size(); }

private:
    std::deque<Value> values_;
    std::vector<Index> slots_ = std::vector<Index>(16, empty_slot);

    std::size_t slot(const Value& value, const std::vector<Index>& table) const {
        const auto mask = table.size() - 1;
        auto i = Hash{}(value) & mask;
        while (table[i] != empty_slot && !(values_[table[i]] == value))
            i = (i + 1) & mask;
        return i;
    }

    void grow() {
        std::vector<Index> next(slots_.size() * 2, empty_slot);
        for (Index i = 0; i < values_.size(); ++i)
            next[slot(values_[i], next)] = i;
        slots_.swap(next);
    }
};

// Exact membership of already interned dense identifiers.
class Bitmap {
public:
    bool insert(Index value) {
        const auto word = value / 64;
        if (word >= words_.size())
            words_.resize(std::size_t(word) + 1);
        const auto bit = std::uint64_t(1) << (value % 64);
        const bool fresh = (words_[word] & bit) == 0;
        words_[word] |= bit;
        return fresh;
    }
private:
    std::vector<std::uint64_t> words_;
};

// Mix adjacent IDs before masking with a power-of-two table size.
inline std::uint64_t mix(std::uint64_t x) {
    x ^= x >> 30;
    x *= UINT64_C(0xbf58476d1ce4e5b9);
    x ^= x >> 27;
    x *= UINT64_C(0x94d049bb133111eb);
    return x ^ (x >> 31);
}

template<class Sequence>
struct SequenceHash {
    std::size_t operator()(const Sequence& seq) const {
        std::uint64_t h = seq.size();
        for (const auto& x : seq)
            h = mix(h ^ (std::hash<typename Sequence::value_type>{}(x) +
                         UINT64_C(0x9e3779b97f4a7c15)));
        return static_cast<std::size_t>(h);
    }
};

} // namespace gjp::detail
