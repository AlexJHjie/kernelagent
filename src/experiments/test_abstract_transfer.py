"""Test the observable prerequisites for carrying an abstract operation across APIs."""
import unittest
from agent.experience_schema import Experience
from agent.transfer_checks import transfer_support


class TransferTests(unittest.TestCase):
    def check(self, role, change, witness):
        item = Experience(experience_id="test", abstraction_level="L2", operation_set=(role,))
        return transfer_support(item, change, witness)

    def test_match_requires_an_operation_on_both_sides(self):
        change = "+if (!valid) { release_sock(sk); return -EINVAL; }"
        local = "lib/sample.c\n8 lock_sock(sk);\n9 if (sk->sk_state != X) { sk->sk_state = Y; }\n10 release_sock(sk);"
        self.assertTrue(self.check("invalid_state", change, local))
        self.assertFalse(self.check("invalid_state", change, local.replace("release_sock(sk)", "release_sock(s)")))
        self.assertFalse(self.check("invalid_state", change, local.replace("9 if", "other.c\n9 if")))
        self.assertFalse(self.check("invalid_state", change, local.replace("9 if", "9 // if")))
        self.assertFalse(self.check("invalid_state", "+/* " + change[1:] + " */", local))
        self.assertFalse(self.check("invalid_state", change + "\n-" + change[1:], local))
        self.assertFalse(self.check("invalid_state", "-if (!valid) return -EINVAL;", local))

    def test_no_transfer_from_shared_vocabulary_alone(self):
        self.assertFalse(self.check("release_owner", "+kfree(ctx);", "net/f.c\n4 callback(cb_context);"))
        self.assertFalse(self.check("lock_order", "+lock(a);", "net/f.c\n4 lock(a);"))
        self.assertFalse(self.check("range", "+if (size) return -EINVAL;", "net/f.c\n1 if (size) return -EINVAL;"))

    def test_callback_context_is_distinct_from_terminal_storage(self):
        release = "+kfree(f->slot);\n+f->slot = NULL;"
        cleanup = "lib/f.c\n5 device_free(f);\n6 if (f->slot) kfree(f->slot);"
        self.assertTrue(self.check("release_owner", release, cleanup))
        self.assertFalse(self.check("release_owner", release, cleanup + "\n7 callback(cb_context);"))
