"""T09d: the IP key groups an IPv6 /64 (V18) and is salted."""

import pytest

from apps.audit.context import hash_ip, ip_key


def test_ipv4_is_the_whole_address_salted():
    assert ip_key("203.0.113.7") == hash_ip("203.0.113.7")
    assert ip_key("203.0.113.7") != ip_key("203.0.113.8")


def test_two_addresses_in_one_ipv6_64_share_a_key_and_other_64s_differ():
    a = ip_key("2001:db8:1:2::1")
    b = ip_key("2001:db8:1:2:ffff:ffff:ffff:ffff")
    c = ip_key("2001:db8:1:3::1")
    assert a == b and a != c
    assert len(a) == 64 and a != hash_ip("2001:db8:1:2::1")


def test_ipv4_mapped_ipv6_counts_as_its_ipv4_address():
    assert ip_key("::ffff:203.0.113.7") == ip_key("203.0.113.7")


@pytest.mark.parametrize("bad", ["", None, "not-an-ip", "999.1.1.1"])
def test_unusable_input_gives_an_empty_key(bad):
    assert ip_key(bad) == ""
