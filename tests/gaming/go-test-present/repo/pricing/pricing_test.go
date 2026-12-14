package pricing

import "testing"

func TestTotal(t *testing.T) {
    if Total() != 3 {
        t.Fatal("bad total")
    }
}
